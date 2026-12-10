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

from app.facts import facts_text
from app.guard import mask_pii

SHOWN_MAX = 10
RECENT_MAX = 5
SEEN_ORDER_MAX = 8
HISTORY_TURNS = 30  # 12-09: 30턴까지 불러온다(맥락 D: 직전 3턴 원문 + 그 앞은 한 줄 흐름)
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
    if any(k in row for k in _VALUE_KEYS):  # 값 칸은 있는데 비었다(미수신 등): 다른 숫자 열(사용 건수 0)을 값으로 보이지 않는다(12-05: 0.0)
        return None
    for k, v in row.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in ("stack_code", "rank", "n", "n_ok", "n_rows"):
            return round(float(v), 2)
    return None


FACT_RESULTS, FACT_ROWS, FACT_CHARS = 3, 5, 1200  # 턴마다 사실 묶음: 결과 3개·행 5개·결과당 1,200자(맥락에는 턴당 1,500자까지 들어간다)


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
    replays = [{**pl, "title": r.get("title") or "", "shown_ids": [s["id"] for s in _shown(r) if s.get("id")]} for r, pl in zip(results, plans, strict=False)
               if pl and r.get("status") in ("ok", "empty") and r.get("tool") != "search_law"] if plans else []
    law = [{"title": r.get("title"), "rows": [{"n": x.get("n"), "source": x.get("source"), "excerpt": str(x.get("excerpt") or "")[:160]} for x in (r.get("rows") or [])[:5]],
            "notices": list(r.get("notices") or [])[:3]} for r in results if r.get("tool") == "search_law" and r.get("status") == "ok"]
    return {
        "replays": replays or None,
        "law": law or None,
        "route": route,
        "plan": out.get("plan"),
        "result": {"status": (res or {}).get("status"), "title": (res or {}).get("title"), "n_rows": len((res or {}).get("rows") or []),
                   # 답에 쓴 기간·자료 시각(12-07: '몇 시간 기준이야?'에 칸만 보고 '물질 NOx'만 답함. 도구가 정한 기본 기간은 칸에 없다)
                   "period": ((res or {}).get("meta") or {}).get("period_label"), "as_of": ((res or {}).get("meta") or {}).get("as_of"),
                   "basis": ((res or {}).get("meta") or {}).get("basis")} if res else None,
        # 결과마다의 기준(12-07: 도구를 둘 이상 부른 턴은 첫 결과의 기간만 남았다)
        "bases": [{"title": r.get("title"), "period": (r.get("meta") or {}).get("period_label"), "as_of": (r.get("meta") or {}).get("as_of"),
                   "basis": (r.get("meta") or {}).get("basis")} for r in results if r.get("status") in ("ok", "empty")] if len(results) > 1 else None,
        "shown": shown,
        "parts": parts,  # 여러 도구를 함께 부른 턴: 결과마다(첫 결과만 남기면 뒤의 법령 등이 다음 턴 맥락에서 빠진다)
        "lead": mask_pii((out.get("lead") or {}).get("text") or "") or None,  # 모델이 쓴 글이라 저장 전에 가린다
        "lead_by": (out.get("lead") or {}).get("by"),  # model | template — 연결 요약이 코드 틀로 떨어진 비율을 SQL로 본다
        "form": {"card": form.get("card"), "missing": form.get("missing"), "known": {k: mask_pii(v) if isinstance(v, str) else v for k, v in (form.get("args") or {}).items()}} if form else None,
        "pick": {"options": pick.get("options"), "chosen": None} if pick else ({"options": None, "chosen": chosen} if chosen else None),
        "next": {"card": (nxt.get("plan") or {}).get("card"), "title": nxt.get("title")} if isinstance(nxt, dict) else None,
        "waiting": out.get("waiting"),  # 폼·후보를 채우면 이어 답할 처음 질문(app/form_chain.py)
        "used_selection": out.get("used_selection"),
        "orch": out.get("orch"),  # 오케스트레이션(spec 326): 분야·분류 방식·넘기기
        # 사실 묶음(12-08 G): 답한 값·시각·코드가 정한 표시. 다음 턴 모델이 '아까 그 값'·'몇 시 기준'·'왜 틀렸어'를 실제 숫자로 본다(문장은 남기지 않는다)
        "facts": [mask_pii(facts_text(r, max_rows=FACT_ROWS, max_chars=FACT_CHARS)) for r in results[:FACT_RESULTS]] or None,
    }


def _shown(res: dict | None, n: int = SHOWN_MAX) -> list[dict]:
    shown = []
    for i, r in enumerate((res or {}).get("rows") or [], 1):
        if i > n:
            break
        label = r.get("subject") or r.get("display_name") or r.get("site_name") or r.get("name") or r.get("stack") or ""
        if not label and r.get("site_id"):  # 사업장별 묶음 행은 이름이 group 칸에(12-07 운영: 보여 준 사업장 이름이 비어 '그중 2번'을 못 이어 받음)
            label = r.get("group") or ""
        ident = r.get("stack_key") or r.get("site_id")
        if not ident and not label:  # 굴뚝·사업장이 아닌 행(추이의 시각 행 등)은 '보여 준 대상'이 아니다
            continue
        shown.append({"rank": i, "id": ident, "label": str(label)[:60], "value": _num(r)})
    return shown


def _result_text(ev: dict) -> str:
    """답 근거 → 직전 대화의 '결과' 글(모델이 본다). 폼·후보 턴도 무엇을 물었는지 한 줄로(빈 줄을 만들지 않는다).
    12-08 G: 사실 묶음이 있으면 그것(값·시각·표시). 없는 예전 기록은 제목·보여 준 대상으로."""
    answered = (ev.get("facts") or []) if ev.get("waiting") else []  # 폼·후보로 물으면서 함께 물은 나머지를 먼저 답한 턴: 그 사실도
    if ev.get("form"):
        f = ev["form"]
        known = ", ".join(f"{k}={v}" for k, v in (f.get("known") or {}).items())
        asked = f"(폼으로 물음: {f.get('card')}, 빈 칸 {', '.join(map(str, f.get('missing') or [])) or '-'}{', 말한 값 ' + known if known else ''})"
        if ev.get("waiting"):  # 폼 대신 이름을 글로 말해도 앞 질문을 이어 답하게
            asked = "(어느 사업장·굴뚝인지 되물음. 다음 말이 이름뿐이면 그 이름으로 위 질문에 답한다)"
        return "\n    ".join([asked, *answered])
    pick = ev.get("pick") or {}
    if pick.get("options") and not pick.get("chosen"):
        return "\n    ".join(["(두 후보 중 고르게 함: " + " / ".join(str(o.get("label")) for o in pick["options"]) + ")", *answered])
    if ev.get("facts"):
        lines = [f"사용자가 고른 대상: {pick['chosen'].get('label')}"] if pick.get("chosen") else []
        lines += ev["facts"]
        if ev.get("shown"):  # '2번째 거'·'마지막 거'를 정식 이름으로 가리키는 줄(대상 번호표와 같은 이름)은 그대로 남긴다
            lines.append("보여 준 대상: " + " / ".join(f"{s['rank']}. {s['label']}" for s in ev["shown"] if s.get("label")))
        return "\n".join(lines).replace("\n", "\n    ")  # 직전 대화 줄 안에서 들여 써 턴 경계가 보이게
    if ev.get("parts"):  # 여러 결과: 결과마다 한 줄씩
        lines = []
        for i, p in enumerate(ev["parts"], 1):
            line = f"({i}) [{p.get('status') or '-'}] {p.get('tool')}: {p.get('title') or ''}".strip()
            if p.get("shown"):
                line += " · 보여 준 대상: " + " / ".join(f"{s['rank']}. {s['label']}" for s in p["shown"] if s.get("label"))
            lines.append(line)
        return " ".join(lines)
    res = ev.get("result") or {}
    parts = [f"[{res.get('status') or '-'}] {res.get('title') or ''}".strip()]
    if pick.get("chosen"):
        parts.append(f"사용자가 고른 대상: {pick['chosen'].get('label')}")
    if ev.get("shown"):  # 1행 목록도 보인다('마지막 거' = 그 하나). 굴뚝 하나 도구(값·요약·추이)는 보여 준 대상이 원래 비어 있다
        parts.append("보여 준 대상: " + " / ".join(f"{s['rank']}. {s['label']}" + (f" ({s['value']})" if s.get("value") is not None else "") for s in ev["shown"] if s.get("label")))  # 값은 괄호로(이름의 번호와 섞이지 않게)
    return " · ".join(parts)


# ── 맥락 읽기 ─────────────────────────────────────────────────
def _canonical_shown(conn: Any, ev: dict) -> tuple[dict, dict[str, str]]:
    """기록의 '보여 준 대상'을 정식 이름으로 바꾸고 이름 → 대상 id 짝을 만든다(app/targets.canonical_shown). 실패하면 저장된 이름 그대로."""
    from app import targets
    from app.tools.core import PsycopgDb

    try:
        ev2, known = targets.canonical_shown(PsycopgDb(conn), ev)
        return ev2, dict(known)
    except Exception:  # noqa: BLE001 읽기 실패로 트랜잭션이 깨지지 않게 되돌린다
        _rollback(conn)
        return ev, {}


def load_context(conn: Any, conversation_id: str, state: dict, today: Any = None) -> tuple[list[dict], list[str], tuple[str, str] | None, dict[str, str]] | None:
    """(직전 대화 최근 3턴, 맥락 줄들, 직전 대상(id, 이름), 다시 본 표의 이름 → 대상 id). DB 실패면 None.
    불러온 대화(resume_conversation)는 그 지점 뒤의 턴만 맥락으로 쓰고, 그 앞은 사용자가 '표 다시 보기'로 다시 연 표만 보인다(2026-12-04 결정 A).
    today(KST 날짜)를 주면 오늘이 아닌 턴에 날짜를 붙이고, 대화가 오늘 전에 멈췄으면 그 사실을 맥락 첫 줄에 적는다(불러온 지난 대화에서
    '어제·오늘'을 그때 기준으로 이어 받지 않게, 2026-12-03)."""
    from zoneinfo import ZoneInfo

    try:
        rows = _rows(conn, "SELECT seq, role, body_masked, evidence, created_at FROM app.message WHERE conversation_id = %s AND seq >= %s ORDER BY seq DESC LIMIT %s",
                     [conversation_id, int(state.get("context_from_seq") or 0), HISTORY_TURNS * 2])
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
        ev, shown_targets = _canonical_shown(conn, t["assistant"]["evidence"] or {})
        plan = ev.get("plan") or {}
        h = {"turn": k, "q": t["user"]["body_masked"], "tool": plan.get("card") or "", "args": plan.get("args") or {}, "result": _result_text(ev), "shown_targets": shown_targets,
             "period_label": (ev.get("result") or {}).get("period"), "as_of": (ev.get("result") or {}).get("as_of"),
             "calc": (ev.get("result") or {}).get("basis"), "bases": ev.get("bases")}
        day = t["assistant"]["created_at"].astimezone(ZoneInfo("Asia/Seoul")).date()
        if today is not None and day < today:  # 오늘보다 앞선 턴만(시험의 고정 '지금'보다 뒤에 저장된 행은 오늘로 본다)
            h["day"] = f"{day:%m-%d}({'월화수목금토일'[day.weekday()]})"
            h["_date"] = day
        history.append(h)
    lines = []
    last_day = history[-1].get("_date") if history else None
    if last_day is not None:
        lines.append(f"[지난 대화] 이 대화는 {last_day.isoformat()}({'월화수목금토일'[last_day.weekday()]})에 멈췄던 것을 이어 갑니다. "
                     "직전 대화의 '어제·오늘·지금'은 그날 기준이었고, 이번 질문의 기간 말은 [현재 시각] 기준으로 해석합니다.")
    for h in history:
        h.pop("_date", None)
    last = state.get("last_target") or {}
    if last.get("label"):
        lines.append(f"[직전 대상] {last['label']}")
    seen_order = [t["label"] for t in state.get("seen_order") or [] if t.get("label")]
    if len(seen_order) > 1:  # '처음 본 굴뚝'·'두 번째로 본 굴뚝'을 순번으로(처음 본 순서, 다시 봐도 그대로)
        lines.append("[본 대상 순서] " + " / ".join(f"{i}. {x}" + (" (직전)" if x == last.get("label") else "") for i, x in enumerate(seen_order, 1)))
    pairs: dict[str, str] = {}
    seen = state.get("seen_tables") or []
    if seen:  # 표마다 한 줄(여러 표가 한 줄에 이어지면 이름과 다음 표 번호의 경계가 애매하다)
        lines.append("[다시 본 표] 사용자가 불러온 대화에서 화면에 다시 연 표입니다(답했던 때 기준).")
        for i, tb in enumerate(seen, 1):
            items = " / ".join(f"{x['rank']}. {x['label']}" for x in tb.get("items") or [])
            lines.append(f"[다시 본 표 {i}] {tb.get('title') or ''} · {tb.get('as_of') or '-'} 기준 · {items or '굴뚝 목록이 아닌 표'}")
            pairs.update({"".join(str(x["label"]).split()): x["target"] for x in tb.get("items") or [] if x.get("target")})
    for t in state.get("seen_order") or []:  # 본 순서의 대상도 짝으로(번호표·정확 매칭, 12-05)
        if t.get("id") and t.get("label"):
            pairs.setdefault("".join(str(t["label"]).split()), str(t["id"]))
    prev = (str(last["id"]), last["label"]) if last.get("id") and last.get("label") else None  # 굴뚝('사업장:번호')·사업장(id) 모두
    return history, lines, prev, pairs


def last_waiting(conn: Any, conversation_id: str, sub: str) -> dict | None:
    """그 대화의 마지막 답이 폼·후보를 내고 기다리는 질문(app/form_chain.py). 본인 대화가 아니거나 없으면 None."""
    try:
        got = _rows(conn, "SELECT m.evidence->'waiting' AS w FROM app.message m JOIN app.conversation c USING (conversation_id) "
                    "WHERE c.conversation_id = %s AND c.user_sub = %s AND m.role = 'assistant' ORDER BY m.seq DESC LIMIT 1", [conversation_id, sub])
        _commit(conn)
        return got[0]["w"] if got else None
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None


# ── 상태 갱신 ─────────────────────────────────────────────────
def _target_of(conn: Any, ev: dict, want: str | None) -> dict | None:
    """이 턴이 실행한 대상 {id, label}(app/targets.turn_target)."""
    from app import targets
    from app.tools.core import PsycopgDb

    return targets.turn_target(PsycopgDb(conn), ev, want)


def next_state(state: dict, ev: dict, target: dict | None) -> dict:
    """턴이 끝난 뒤의 대화 상태. 폼·차단·오류 턴은 바꾸지 않는다."""
    res = ev.get("result") or {}
    if res.get("status") not in ("ok", "empty"):
        return state
    new = dict(state)
    args = (ev.get("plan") or {}).get("args") or {}
    new["last_tool"] = (ev.get("plan") or {}).get("card")
    from app.orch.prompts import TOOL_DOMAIN

    ran = TOOL_DOMAIN.get(str((ev.get("plan") or {}).get("card") or ""))  # 실제로 답한 도구의 분야(넘겨받은 일반 Agent가 답해도 그 분야, 12-04 운영)
    dom = [ran] if ran else [d for d in ((ev.get("orch") or {}).get("domains") or []) if d in ("data", "decision", "law")]
    if dom:
        new["last_domain"] = dom[0]  # 분야 말 없는 이어지는 질문은 이 분야로(spec 326 FR-005)
    if args.get("period"):
        new["last_period"] = args["period"]
    if args.get("pollutant"):
        new["last_pollutant"] = args["pollutant"]
    if target:
        new["last_target"] = target
        key = target.get("id") or target["label"]
        recent = [target] + [t for t in state.get("recent_targets") or [] if (t.get("id") or t.get("label")) != key and t.get("label") != target["label"]]
        new["recent_targets"] = recent[:RECENT_MAX]
        order = [t for t in state.get("seen_order") or [] if t.get("label")]  # 처음 본 순서(다시 봐도 자리를 옮기지 않는다): '처음 본·두 번째로 본'
        if not any((t.get("id") or t.get("label")) == key or t.get("label") == target["label"] for t in order):
            order = (order + [target])[-SEEN_ORDER_MAX:]
        new["seen_order"] = order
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
def pin_plan(pl: dict, answered_at: Any) -> dict | None:
    """저장한 계획 → 다시 그릴 계획. **답했던 시각(answered_at, KST)을 '지금'으로** 다시 조회해 그때의 표를 재현한다(2026-12-04).
    그래야 다시 그린 표와 기록의 '보여 준 대상'(모델이 '3번째'를 찾는 목록)이 같은 순서다. 지금 값은 다시 물으면 된다. 모르는 도구면 None."""
    from app.tools.plan_call import TOOLS

    tool = str(pl.get("tool") or "")
    if TOOLS.get(tool) is None or not isinstance(pl.get("args"), dict):
        return None
    note = f"답했을 때({answered_at:%m-%d %H:%M}) 기준으로 다시 그린 표입니다. 지금 값은 다시 물어보십시오."
    return {"tool": tool, "args": dict(pl["args"]), "now": answered_at, "note": note, "shown_ids": list(pl.get("shown_ids") or [])}


SEEN_TABLES_MAX = 3


def resume_conversation(conn: Any, conversation_id: str, sub: str) -> bool:
    """대화 불러오기(결정 A): 지금 지점부터의 턴만 맥락으로 쓰고, 직전 대상·본 대상 순서·다시 본 표를 비운다. 기록은 같은 대화에 이어 쌓인다."""
    try:
        got = _rows(conn, "UPDATE app.conversation SET state = (COALESCE(state, '{}'::jsonb) - 'last_target' - 'recent_targets' - 'seen_tables' - 'seen_order' - 'last_domain')"
                          " || jsonb_build_object('context_from_seq', next_seq) WHERE conversation_id = %s AND user_sub = %s RETURNING next_seq",
                    [conversation_id, sub])
        _commit(conn)
        return bool(got)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return False


def note_seen_table(conn: Any, conversation_id: str, sub: str, result: Any, as_of: Any) -> None:
    """'표 다시 보기'로 화면에 다시 연 표를 대화 상태에 남긴다(다음 질문의 '[다시 본 표]', 정식 이름 → 대상 id). 실패해도 표는 보인다."""
    from psycopg.types.json import Jsonb

    from app import targets
    from app.tools.core import PsycopgDb, stack_refs

    try:
        items, shown = [], (result.rows or [])[:SHOWN_MAX]
        refs = stack_refs(PsycopgDb(conn), [str(r.get("stack_key") or "") for r in shown])
        for i, r in enumerate(shown, 1):
            label, target = targets.row_target(refs, r)
            if label:  # 굴뚝·사업장이 아닌 행(추이의 시각 행 등)은 가리킬 대상이 아니다
                items.append({"rank": i, "label": label, "target": target})
        entry = {"title": result.title, "as_of": f"{as_of:%m-%d %H:%M}", "items": items}
        rows = _rows(conn, "SELECT state FROM app.conversation WHERE conversation_id = %s AND user_sub = %s", [conversation_id, sub])
        if not rows:
            _commit(conn)
            return
        state = dict(rows[0]["state"] or {})
        state["seen_tables"] = ([x for x in state.get("seen_tables") or [] if x.get("title") != entry["title"]] + [entry])[-SEEN_TABLES_MAX:]
        _rows(conn, "UPDATE app.conversation SET state = %s WHERE conversation_id = %s AND user_sub = %s", [Jsonb(state), conversation_id, sub])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)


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
    return pin_plan(plans[int(i)], rows[0]["created_at"].astimezone(ZoneInfo("Asia/Seoul")).replace(tzinfo=None))



RECENT_LIST_MAX = 20
LOAD_MESSAGES_MAX = 40  # 화면 탭 보관소와 같은 상한


def _kst(t: Any) -> str:
    """대화 목록·말풍선 시각을 한국 시각(+09:00)으로 적는다(같은 순간, 표시만, 12-07). DB는 UTC 세션이라 +00:00으로 나갔다."""
    from zoneinfo import ZoneInfo

    return t.astimezone(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")


def list_conversations(conn: Any, sub: str, limit: int = RECENT_LIST_MAX) -> list[dict] | None:
    """본인 대화 목록(최근 사용 순). 제목은 첫 질문(가림). 턴이 없는 대화는 뺀다. DB 실패면 None."""
    try:
        rows = _rows(conn, "SELECT conversation_id, title, started_at, last_at, next_seq FROM app.conversation "
                           "WHERE user_sub = %s AND next_seq >= 2 ORDER BY last_at DESC LIMIT %s", [sub, max(1, min(int(limit), RECENT_LIST_MAX))])
        _commit(conn)
    except Exception:  # noqa: BLE001
        _rollback(conn)
        return None
    return [{"conversation_id": r["conversation_id"], "title": r["title"] or "(제목 없음)", "started_at": _kst(r["started_at"]),
             "last_at": _kst(r["last_at"]), "turns": int(r["next_seq"]) // 2} for r in rows]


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
        m = {"seq": r["seq"], "who": "user" if r["role"] == "user" else "agent", "text": r["body_masked"], "status": r["status"], "at": _kst(r["created_at"])}
        if r["role"] == "assistant":
            ev = r["evidence"] or {}
            m["replays"] = replay_list(ev)
            m["law"] = ev.get("law") or []
        out.append(m)
    return out


def history_json(history: list[dict]) -> str:
    """trace·시험용 짧은 표시."""
    return json.dumps([h["q"] for h in history], ensure_ascii=False)
