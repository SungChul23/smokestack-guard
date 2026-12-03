"""에이전트 대화 상태 저장(spec 323). 운영(로그인)에서만 RDS의 app.conversation·app.message·app.query_log에 요약 기록을 남긴다.

- 저장이 켜진 대화에서는 모델 맥락의 직전 대화를 **서버 기록으로만** 만든다(화면이 보낸 글은 쓰지 않는다).
- 대화는 언제나 "대화 id + 사용자(sub)"로 함께 찾는다. 남의 것·없는 것·지워진 것이면 조용히 새 대화를 만든다.
- 답은 문장 대신 근거(실행 계획·결과 상태·보여 준 대상 상위 10·폼·후보·꼬리물기)로 요약해 남긴다. 결과 표 전체는 남기지 않는다.
- 저장·읽기가 실패해도 답은 막지 않는다(호출한 쪽이 False·None을 받고 계속). 실패하면 연결을 되돌려(rollback) 같은 연결의 조회를 막지 않는다.
- 기록 형식: specs/d-analytics/323-agent-conversation-state/contracts/conversation-record.md
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import UTC
from typing import Any

from app.guard import mask_pii

SHOWN_MAX = 10
RECENT_MAX = 5
HISTORY_TURNS = 3
TITLE_CHARS = 60
LOCAL_SUBS = {"", "local-dev"}
_VALUE_KEYS = ("value", "score", "ratio_pct", "pct", "max", "mean", "last", "rate")


def store_enabled(sub: str | None) -> bool:
    """운영 로그인에서만 저장한다. 로컬(로그인 건너뜀)·스위치 꺼짐이면 False(지금처럼 화면이 보낸 3턴으로 동작)."""
    if os.environ.get("AUTH_DISABLED") == "1" or os.environ.get("AGENT_CONVERSATION_STORE") == "0":
        return False
    return (sub or "") not in LOCAL_SUBS


def _rollback(conn: Any) -> None:
    try:
        if not conn.autocommit:
            conn.rollback()
    except Exception:  # noqa: BLE001
        pass


def _commit(conn: Any) -> None:
    if not conn.autocommit:
        conn.commit()  # 앱 연결은 자동 커밋이 아니다(report_snapshot과 같은 방식)


def _rows(conn: Any, sql: str, params: list) -> list[dict]:
    from psycopg.rows import dict_row

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else []


# ── 대화 찾기·만들기 ──────────────────────────────────────────
def open_conversation(conn: Any, sub: str, conversation_id: str | None) -> tuple[str, dict, bool] | None:
    """(대화 id, 상태, 새로 만들었나). 남의 id·없는 id면 새로 만든다. DB 실패면 None."""
    try:
        if conversation_id:
            rows = _rows(conn, "SELECT conversation_id, state FROM app.conversation WHERE conversation_id = %s AND user_sub = %s", [conversation_id, sub])
            if rows:
                _commit(conn)
                return rows[0]["conversation_id"], dict(rows[0]["state"] or {}), False
        new_id = secrets.token_urlsafe(18)
        _rows(conn, "INSERT INTO app.conversation (conversation_id, user_sub) VALUES (%s, %s)", [new_id, sub])
        _commit(conn)
        return new_id, {}, True
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None


# ── 답 요약 ───────────────────────────────────────────────────
def _num(row: dict) -> float | None:
    for k in _VALUE_KEYS:
        v = row.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return round(float(v), 2)
    for k, v in row.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in ("stack_code", "rank", "n", "n_ok", "n_rows"):
            return round(float(v), 2)
    return None


def summarize_answer(out: dict, route: str = "ask", chosen: dict | None = None) -> dict:
    """답 근거(계약 2절). out: chat.ask 또는 카드 실행의 결과 모양."""
    results = out.get("results") or ([out["result"]] if out.get("result") else [])
    res = results[0] if results else None
    shown = _shown(res)
    parts = [{"tool": r.get("tool"), "status": r.get("status"), "title": r.get("title"), "n_rows": len(r.get("rows") or []), "shown": _shown(r, 5)} for r in results] if len(results) > 1 else None
    form = out.get("form")
    pick = out.get("pick")
    nxt = out.get("next")
    plans = out.get("plans") or []
    # 표 다시 보기(대화 불러오기): 표·그래프 자료는 저장하지 않고 결과마다 실행 계획(도구·칸)만 남긴다. 법령 결과는 근거 표를 짧게 남긴다(다시 부르지 않게)
    replays = [{**pl, "title": r.get("title") or ""} for r, pl in zip(results, plans, strict=False)
               if pl and r.get("status") in ("ok", "empty") and r.get("tool") != "search_law"] if plans else []
    law = [{"title": r.get("title"), "rows": [{"n": x.get("n"), "source": x.get("source"), "excerpt": str(x.get("excerpt") or "")[:160]} for x in (r.get("rows") or [])[:5]],
            "notices": list(r.get("notices") or [])[:3]} for r in results if r.get("tool") == "search_law" and r.get("status") == "ok"]
    return {
        "replays": replays or None,
        "law": law or None,
        "route": route,
        "plan": out.get("plan"),
        "result": {"status": (res or {}).get("status"), "title": (res or {}).get("title"), "n_rows": len((res or {}).get("rows") or [])} if res else None,
        "shown": shown,
        "parts": parts,  # 여러 도구를 함께 부른 턴: 결과마다(첫 결과만 남기면 뒤의 법령 등이 다음 턴 맥락에서 빠진다)
        "lead": mask_pii((out.get("lead") or {}).get("text") or "") or None,  # 모델이 쓴 글이라 저장 전에 가린다
        "lead_by": (out.get("lead") or {}).get("by"),  # model | template — 연결 요약이 코드 틀로 떨어진 비율을 SQL로 본다
        "form": {"card": form.get("card"), "missing": form.get("missing"), "known": {k: mask_pii(v) if isinstance(v, str) else v for k, v in (form.get("args") or {}).items()}} if form else None,
        "pick": {"options": pick.get("options"), "chosen": None} if pick else ({"options": None, "chosen": chosen} if chosen else None),
        "next": {"card": (nxt.get("plan") or {}).get("card"), "title": nxt.get("title")} if isinstance(nxt, dict) else None,
        "used_selection": out.get("used_selection"),
    }


def _shown(res: dict | None, n: int = SHOWN_MAX) -> list[dict]:
    shown = []
    for i, r in enumerate((res or {}).get("rows") or [], 1):
        if i > n:
            break
        label = r.get("subject") or r.get("display_name") or r.get("site_name") or r.get("name") or ""
        shown.append({"rank": i, "id": r.get("stack_key") or r.get("site_id"), "label": str(label)[:60], "value": _num(r)})
    return shown


def _result_text(ev: dict) -> str:
    """답 근거 → 직전 대화의 '결과' 글(모델이 본다). 폼·후보 턴도 무엇을 물었는지 한 줄로(빈 줄을 만들지 않는다)."""
    if ev.get("form"):
        f = ev["form"]
        known = ", ".join(f"{k}={v}" for k, v in (f.get("known") or {}).items())
        return f"(폼으로 물음: {f.get('card')}, 빈 칸 {', '.join(map(str, f.get('missing') or [])) or '-'}{', 말한 값 ' + known if known else ''})"
    pick = ev.get("pick") or {}
    if pick.get("options") and not pick.get("chosen"):
        return "(두 후보 중 고르게 함: " + " / ".join(str(o.get("label")) for o in pick["options"]) + ")"
    if ev.get("parts"):  # 여러 결과: 결과마다 한 줄씩
        lines = []
        for i, p in enumerate(ev["parts"], 1):
            line = f"({i}) [{p.get('status') or '-'}] {p.get('tool')}: {p.get('title') or ''}".strip()
            if p.get("shown") and len(p["shown"]) > 1:
                line += " · 보여 준 대상: " + " / ".join(f"{s['rank']}. {s['label']}" for s in p["shown"])
            lines.append(line)
        return " ".join(lines)
    res = ev.get("result") or {}
    parts = [f"[{res.get('status') or '-'}] {res.get('title') or ''}".strip()]
    if pick.get("chosen"):
        parts.append(f"사용자가 고른 대상: {pick['chosen'].get('label')}")
    if ev.get("shown") and len(ev["shown"]) > 1:
        parts.append("보여 준 대상: " + " / ".join(f"{s['rank']}. {s['label']}" + (f" {s['value']}" if s.get("value") is not None else "") for s in ev["shown"]))
    return " · ".join(parts)


# ── 맥락 읽기 ─────────────────────────────────────────────────
def load_context(conn: Any, conversation_id: str, state: dict) -> tuple[list[dict], list[str], tuple[str, str] | None] | None:
    """(직전 대화 최근 3턴, 맥락 줄들, 직전 대상(id, 이름)). DB 실패면 None."""
    try:
        rows = _rows(conn, "SELECT seq, role, body_masked, evidence FROM app.message WHERE conversation_id = %s ORDER BY seq DESC LIMIT %s", [conversation_id, HISTORY_TURNS * 2])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None
    by_turn: dict[int, dict] = {}
    for r in rows:
        by_turn.setdefault(r["seq"] // 2, {})[r["role"]] = r
    history = []
    for k in sorted(by_turn):
        t = by_turn[k]
        if "user" not in t or "assistant" not in t:
            continue
        ev = t["assistant"]["evidence"] or {}
        plan = ev.get("plan") or {}
        history.append({"q": t["user"]["body_masked"], "tool": plan.get("card") or "", "args": plan.get("args") or {}, "result": _result_text(ev)})
    lines = []
    last = state.get("last_target") or {}
    if last.get("label"):
        lines.append(f"[직전 대상] {last['label']}")
    older = [t["label"] for t in state.get("recent_targets") or [] if t.get("label") and t.get("label") != last.get("label")][:RECENT_MAX]
    if older:
        lines.append(f"[앞서 본 대상] {', '.join(older)}")
    prev = (last["id"], last["label"]) if last.get("id") and ":" in str(last["id"]) and last.get("label") else None
    return history, lines, prev


# ── 상태 갱신 ─────────────────────────────────────────────────
def _resolve_name(conn: Any, name: str, card: str, want: str) -> str | None:
    """이름으로 부른 대상 → '사업장id:굴뚝번호'(굴뚝) 또는 사업장id. 서버가 실행할 때와 같은 이름 해석을 쓴다."""
    from datetime import datetime

    from app.tools.core import PsycopgDb, Scope
    from app.tools.plan_call import Ctx, resolve_scope

    r = resolve_scope(Ctx(PsycopgDb(conn), datetime.now(), []), {"scope": "stack_named" if want == "stack" else "site_named", "name": name}, card, want=want)
    if not isinstance(r, Scope):
        return None
    if r.stack_key:
        rows = _rows(conn, "SELECT site_id, stack_code FROM ref.v_stack WHERE stack_key = %s", [r.stack_key])
        return f"{rows[0]['site_id']}:{rows[0]['stack_code']}" if rows else None
    return r.site_ids[0] if r.site_ids else None


def _target_of(conn: Any, ev: dict, want: str | None) -> dict | None:
    """이 턴이 대상 하나를 실행했으면 {id: '사업장id:굴뚝번호' 또는 사업장id, label: 굴뚝·사업장 이름}.
    표시 이름은 결과 제목이 아니라 대상 이름으로 통일한다(같은 굴뚝이 '…추이'·'…요약'으로 겹쳐 쌓이지 않게)."""
    from app.chat import selected_label
    from app.tools.core import PsycopgDb

    plan = ev.get("plan") or {}
    args = plan.get("args") or {}
    res = ev.get("result") or {}
    if res.get("status") not in ("ok", "empty") or want not in ("stack", "site"):
        return None
    target = str(args.get("target") or "")
    if not target and args.get("name"):
        target = _resolve_name(conn, str(args["name"]), str(plan.get("card") or ""), want) or ""
    if target:
        return {"id": target, "label": selected_label(PsycopgDb(conn), target) or res.get("title") or target}
    if args.get("name"):
        return {"id": None, "label": str(args["name"])}
    return None


def next_state(state: dict, ev: dict, target: dict | None) -> dict:
    """턴이 끝난 뒤의 대화 상태. 폼·차단·오류 턴은 바꾸지 않는다."""
    res = ev.get("result") or {}
    if res.get("status") not in ("ok", "empty"):
        return state
    new = dict(state)
    args = (ev.get("plan") or {}).get("args") or {}
    new["last_tool"] = (ev.get("plan") or {}).get("card")
    if args.get("period"):
        new["last_period"] = args["period"]
    if args.get("pollutant"):
        new["last_pollutant"] = args["pollutant"]
    if target:
        new["last_target"] = target
        key = target.get("id") or target["label"]
        recent = [target] + [t for t in state.get("recent_targets") or [] if (t.get("id") or t.get("label")) != key and t.get("label") != target["label"]]
        new["recent_targets"] = recent[:RECENT_MAX]
    return new


# ── 반응 신호(직전 답이 원한 것이 아니었을 수 있다는 표시) ──────────
# 말을 해석하지 않고 다음 행동의 구조만 본다(정규식으로 '이게 아닌데'를 잡지 않는다). 실패로 단정하지 않고 '검토 후보'로만 쓴다:
# 만족해서 이어 묻는 경우(값 → 추이)도 '고쳐 물음'에 잡힌다. 사람이 주 1회 뽑아 보고 진짜 실패만 평가 세트(hard/)로 옮긴다.
SIGNAL_KINDS = ("refined", "card_after", "abandoned", "rephrase", "new_chat")
_ANSWERED_SOURCES = ("pick", "model")  # 직전에 띄운 후보·폼에 답한 것
_ACCEPTED_SOURCES = ("pick", "model", "next")  # 우리가 권한 길(후보·폼·꼬리물기 카드)을 따른 것


def turn_signals(prev: dict, cur: dict, source: str) -> list[dict]:
    """직전 답 근거(prev)와 이번 턴 근거(cur)·출처로 직전 답에 붙일 신호. 대상 비교는 저장해 둔 target_id로 한다."""
    if not prev:
        return []
    asked_form = bool(prev.get("form"))
    asked_pick = bool((prev.get("pick") or {}).get("options")) and not (prev.get("pick") or {}).get("chosen")
    if asked_form or asked_pick:
        return [] if source in _ANSWERED_SOURCES else [{"kind": "abandoned", "asked": "form" if asked_form else "pick"}]
    if source in _ACCEPTED_SOURCES:
        return []
    same = prev.get("target_id") and prev.get("target_id") == cur.get("target_id")
    if not same or (prev.get("result") or {}).get("status") not in ("ok", "empty"):
        return []
    prev_tool, cur_tool = (prev.get("plan") or {}).get("card"), (cur.get("plan") or {}).get("card")
    if prev.get("route") == "ask" and cur.get("route") == "card":
        return [{"kind": "card_after", "from": prev_tool, "to": cur_tool}]
    if prev_tool and cur_tool and prev_tool != cur_tool:
        return [{"kind": "refined", "from": prev_tool, "to": cur_tool}]
    return []


def _add_signals(conn: Any, conversation_id: str, seq: int, signals: list[dict]) -> None:
    from psycopg.types.json import Jsonb

    _rows(conn, "UPDATE app.message SET evidence = COALESCE(evidence, '{}'::jsonb) || jsonb_build_object('signals', COALESCE(evidence->'signals', '[]'::jsonb) || %s::jsonb) "
          "WHERE conversation_id = %s AND seq = %s AND role = 'assistant' RETURNING seq", [Jsonb(signals), conversation_id, seq])


def mark_last_answer(conn: Any, conversation_id: str, sub: str, kind: str) -> bool:
    """화면만 아는 반응(다르게 묻기·새 대화)을 그 대화의 마지막 답에 붙인다. 본인 대화가 아니거나 답이 없으면 False."""
    if kind not in ("rephrase", "new_chat"):
        return False
    try:
        got = _rows(conn, "SELECT next_seq FROM app.conversation WHERE conversation_id = %s AND user_sub = %s", [conversation_id, sub])
        if not got or int(got[0]["next_seq"]) < 2:
            _commit(conn)
            return False
        _add_signals(conn, conversation_id, int(got[0]["next_seq"]) - 1, [{"kind": kind, "at": _now_iso()}])
        _commit(conn)
        emit_signal(kind, route="screen", tool=None)
        return True
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return False


def emit_signal(kind: str, *, route: str | None, tool: str | None) -> None:
    """반응 신호 한 개를 활동 로그 한 줄(event=agent_signal)로. 서버 로그 → A의 현황판(spec 020)이 날짜별로 센다. 질문 글은 넣지 않는다. 실패해도 무시."""
    try:
        from app.activity_log import emit

        emit("agent_signal", kind=kind, route=route, tool=tool)
    except Exception:  # noqa: BLE001
        pass


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat(timespec="seconds")


# ── 턴 쓰기 ───────────────────────────────────────────────────
def write_turn(
    conn: Any,
    conversation_id: str,
    sub: str,
    state: dict,
    *,
    question: str,
    selected: str | None,
    source: str,
    answer_text: str,
    evidence: dict,
    status: str,
    want: str | None,
    request_id: str,
    route: str,
    latency_ms: dict,
    tokens: dict,
    interpretation: list,
) -> bool:
    """질문·답 두 행 + 상태 갱신 + 질의 기록을 한 트랜잭션으로. 성공하면 True."""
    from psycopg.types.json import Jsonb

    q_masked = mask_pii(question or "")
    sig: list[dict] = []
    try:
        with conn.transaction():
            got = _rows(conn, "UPDATE app.conversation SET next_seq = next_seq + 2, last_at = now() WHERE conversation_id = %s AND user_sub = %s RETURNING next_seq", [conversation_id, sub])
            if not got:
                raise LookupError("대화 없음")
            n = int(got[0]["next_seq"])
            target = _target_of(conn, evidence, want)
            # target_id: 다음 턴이 '같은 대상인가'를 이름 해석 없이 비교하려고. request_id: 답 행 ↔ 질의 기록(app.query_log)을 잇는 열쇠(보고 뷰 v_agent_turn)
            evidence = {**evidence, "target_id": (target or {}).get("id"), "request_id": request_id}
            if n >= 4:  # 직전 답에 반응 신호(같은 트랜잭션: 턴이 저장될 때만 붙는다)
                prev = _rows(conn, "SELECT evidence FROM app.message WHERE conversation_id = %s AND seq = %s AND role = 'assistant'", [conversation_id, n - 3])
                sig = turn_signals((prev[0]["evidence"] or {}) if prev else {}, evidence, source)
                if sig:
                    _add_signals(conn, conversation_id, n - 3, [{**s, "at": _now_iso()} for s in sig])
            _rows(conn, "INSERT INTO app.message (conversation_id, seq, role, body_masked, evidence, status) VALUES (%s, %s, 'user', %s, %s, NULL)",
                  [conversation_id, n - 2, q_masked, Jsonb({"selected": selected, "source": source})])
            _rows(conn, "INSERT INTO app.message (conversation_id, seq, role, body_masked, evidence, status) VALUES (%s, %s, 'assistant', %s, %s, %s)",
                  [conversation_id, n - 1, mask_pii(answer_text or "")[:4000], Jsonb(evidence), status])
            new_state = next_state(state, evidence, target)
            _rows(conn, "UPDATE app.conversation SET state = %s, title = COALESCE(title, %s) WHERE conversation_id = %s",
                  [Jsonb(new_state), q_masked[:TITLE_CHARS], conversation_id])
            _rows(conn, "INSERT INTO app.query_log (request_id, user_sub_hash, question_masked, interpretation, route, latency_ms, tokens, conversation_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (request_id) DO NOTHING",
                  [request_id, hashlib.sha256(sub.encode()).hexdigest()[:32], q_masked, Jsonb(interpretation), route, Jsonb(latency_ms), Jsonb(tokens), conversation_id])
        _commit(conn)
        for s in sig:  # 저장된 뒤에만 활동 로그로도 낸다(A의 현황판 agent_daily가 event별로 센다, spec 020)
            emit_signal(s["kind"], route=route, tool=(evidence.get("plan") or {}).get("card"))
        return True
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return False


# ── 내 최근 대화 불러오기(spec 323 후속, 2026-12-03) ─────────────────
PINNABLE = ("yesterday", "today")


def pin_plan(pl: dict, answered_on: Any) -> dict | None:
    """저장한 계획 → 다시 조회할 계획 + 안내. 어제·오늘은 답한 날 기준 날짜로 고정하고(도구가 날짜 칸을 받을 때),
    지금·최근 N시간처럼 되돌릴 수 없는 기간은 '지금 기준'이라고 알린다. 모르는 도구면 None. answered_on: 답을 저장한 KST 날짜."""
    from datetime import timedelta

    from app.tools.plan_call import TOOLS

    tool = str(pl.get("tool") or "")
    h = TOOLS.get(tool)
    if h is None or not isinstance(pl.get("args"), dict):
        return None
    args = dict(pl["args"])
    period = str(args.get("period") or "")
    if period in PINNABLE and "date" in h.args:
        day = answered_on - timedelta(days=1) if period == "yesterday" else answered_on
        args.update(period="date", date=day.isoformat())
        note = f"그때 본 날({day.isoformat()}) 기준으로 다시 조회했습니다."
    elif period in ("month", "last_month", "date"):
        note = "같은 조건으로 다시 조회했습니다" + (" (이번 달은 지금까지의 값)." if period == "month" else ".")
    else:
        note = "지금 기준으로 다시 조회했습니다. 답할 때와 값이 다를 수 있습니다."
    return {"tool": tool, "args": args, "note": note}


def replay_list(ev: dict) -> list[dict]:
    """답 근거 → 화면에 보일 '표 다시 보기' 목록(번호·제목만. 계획은 서버에 둔다)."""
    return [{"i": i, "title": str(pl.get("title") or "")} for i, pl in enumerate((ev.get("replays") or [])[:5])]


def replay_plan(conn: Any, conversation_id: str, user_sub: str, seq: int, i: int) -> dict | None:
    """본인 대화의 답(seq) i번째 결과 계획을 꺼내 다시 조회할 계획으로. 없거나 남의 대화면 None."""
    from zoneinfo import ZoneInfo

    if not user_sub or not conversation_id:
        return None
    try:
        rows = _rows(conn, "SELECT m.evidence, m.created_at FROM app.message m JOIN app.conversation c ON c.conversation_id = m.conversation_id "
                           "WHERE m.conversation_id = %s AND c.user_sub = %s AND m.seq = %s AND m.role = 'assistant'",
                     [conversation_id, user_sub, int(seq)])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None
    if not rows:
        return None
    plans = (rows[0]["evidence"] or {}).get("replays") or []
    if not 0 <= int(i) < min(len(plans), 5):
        return None
    return pin_plan(plans[int(i)], rows[0]["created_at"].astimezone(ZoneInfo("Asia/Seoul")).date())



RECENT_LIST_MAX = 20
LOAD_MESSAGES_MAX = 40  # 화면 탭 보관소와 같은 상한


def list_conversations(conn: Any, sub: str, limit: int = RECENT_LIST_MAX) -> list[dict] | None:
    """본인 대화 목록(최근 사용 순). 제목은 첫 질문(가림). 턴이 없는 대화는 뺀다. DB 실패면 None."""
    try:
        rows = _rows(conn, "SELECT conversation_id, title, started_at, last_at, next_seq FROM app.conversation "
                           "WHERE user_sub = %s AND next_seq >= 2 ORDER BY last_at DESC LIMIT %s", [sub, max(1, min(int(limit), RECENT_LIST_MAX))])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None
    return [{"conversation_id": r["conversation_id"], "title": r["title"] or "(제목 없음)", "started_at": r["started_at"].isoformat(timespec="seconds"),
             "last_at": r["last_at"].isoformat(timespec="seconds"), "turns": int(r["next_seq"]) // 2} for r in rows]


def load_messages(conn: Any, conversation_id: str, sub: str, limit: int = LOAD_MESSAGES_MAX) -> list[dict] | None:
    """한 대화의 말풍선(최근 limit개, 오래된 것부터). 본인 대화가 아니거나 없으면 None.
    저장한 것은 가린 질문·답 문장과 답 근거 요약뿐이라 표·그래프는 돌아오지 않는다(다시 물으면 보인다)."""
    try:
        own = _rows(conn, "SELECT 1 AS ok FROM app.conversation WHERE conversation_id = %s AND user_sub = %s", [conversation_id, sub])
        if not own:
            _commit(conn)
            return None
        rows = _rows(conn, "SELECT seq, role, body_masked, status, evidence, created_at FROM app.message WHERE conversation_id = %s ORDER BY seq DESC LIMIT %s",
                     [conversation_id, max(2, min(int(limit), LOAD_MESSAGES_MAX))])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None
    out = []
    for r in reversed(rows):
        m = {"seq": r["seq"], "who": "user" if r["role"] == "user" else "agent", "text": r["body_masked"], "status": r["status"], "at": r["created_at"].isoformat(timespec="seconds")}
        if r["role"] == "assistant":
            ev = r["evidence"] or {}
            m["replays"] = replay_list(ev)
            m["law"] = ev.get("law") or []
        out.append(m)
    return out


def history_json(history: list[dict]) -> str:
    """trace·시험용 짧은 표시."""
    return json.dumps([h["q"] for h in history], ensure_ascii=False)
