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
    return {
        "route": route,
        "plan": out.get("plan"),
        "result": {"status": (res or {}).get("status"), "title": (res or {}).get("title"), "n_rows": len((res or {}).get("rows") or [])} if res else None,
        "shown": shown,
        "parts": parts,  # 여러 도구를 함께 부른 턴: 결과마다(첫 결과만 남기면 뒤의 법령 등이 다음 턴 맥락에서 빠진다)
        "lead": (out.get("lead") or {}).get("text"),
        "lead_by": (out.get("lead") or {}).get("by"),  # model | template — 연결 요약이 코드 틀로 떨어진 비율을 SQL로 본다
        "form": {"card": form.get("card"), "missing": form.get("missing"), "known": form.get("args")} if form else None,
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
    try:
        with conn.transaction():
            got = _rows(conn, "UPDATE app.conversation SET next_seq = next_seq + 2, last_at = now() WHERE conversation_id = %s AND user_sub = %s RETURNING next_seq", [conversation_id, sub])
            if not got:
                raise LookupError("대화 없음")
            n = int(got[0]["next_seq"])
            _rows(conn, "INSERT INTO app.message (conversation_id, seq, role, body_masked, evidence, status) VALUES (%s, %s, 'user', %s, %s, NULL)",
                  [conversation_id, n - 2, q_masked, Jsonb({"selected": selected, "source": source})])
            _rows(conn, "INSERT INTO app.message (conversation_id, seq, role, body_masked, evidence, status) VALUES (%s, %s, 'assistant', %s, %s, %s)",
                  [conversation_id, n - 1, mask_pii(answer_text or "")[:4000], Jsonb(evidence), status])
            new_state = next_state(state, evidence, _target_of(conn, evidence, want))
            _rows(conn, "UPDATE app.conversation SET state = %s, title = COALESCE(title, %s) WHERE conversation_id = %s",
                  [Jsonb(new_state), q_masked[:TITLE_CHARS], conversation_id])
            _rows(conn, "INSERT INTO app.query_log (request_id, user_sub_hash, question_masked, interpretation, route, latency_ms, tokens, conversation_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (request_id) DO NOTHING",
                  [request_id, hashlib.sha256(sub.encode()).hexdigest()[:32], q_masked, Jsonb(interpretation), route, Jsonb(latency_ms), Jsonb(tokens), conversation_id])
        _commit(conn)
        return True
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return False


def history_json(history: list[dict]) -> str:
    """trace·시험용 짧은 표시."""
    return json.dumps([h["q"] for h in history], ensure_ascii=False)
