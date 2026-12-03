"""자유 입력 처리: 입력 가드 → (가드레일 입력) → 모델이 도구를 고름 → 코드 검사 → 도구 실행 → 출력 검사 → (가드레일 출력).

흐름의 모든 단계를 trace.steps에 적어 돌려준다(화면의 '통과한 단계'에 그대로 보인다: 입력 · 가드 · 모델 · 검사 · 도구 · 출력).
정책(평가로 정함, specs/d-analytics/321-agent-card-tool-loop/spec.md '측정')
- 모델은 도구와 칸만 고른다. 숫자와 표는 도구 결과를 코드(render.py)가 문장으로 만든다. 모델 글은 도구 없이 거절·안내할 때만 쓴다.
  예외: 여러 결과가 모두 정상이면 맨 위의 연결 요약 1~3문장(compose.py, 결과만 재료로 쓰고 코드가 검사, 탈락하면 코드 틀 한 줄).
- 코드 검사(guards.check_calls)에 걸리면 이유를 알려 주고 1회만 다시 시킨다. 그래도 걸리면 사과한다(부분 답변이 있으면 보여 준다).
- 도구 호출은 5회에서 자른다. 같은 호출을 되풀이하지 않는다.
- 되물을 일은 폼으로 한다(request_form → 화면이 카드 폼을 채워서 연다). 이름이 모호하면 후보 선택(needs_input).
- 법령 검색(search_law)은 요청(검색어·물질)만 기록한다. 실제 검색은 RAG 연결 뒤.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.activity_log import emit
from app.compose import compose
from app.compose import eligible as compose_eligible
from app.docs_search import DocSearch, compose_text
from app.guard import check_input, mask_pii, normalize
from app.guard_result import BLOCKED_OUTPUT
from app.guardrail import Guardrail, guard_log
from app.prompt import SYSTEM
from app.tools.core import ToolResult, col, date_table
from app.tools.guards import ASK_IN_TEXT_PROBLEM, LEAK_REPLY, check_calls, leaks_prompt
from app.tools.llm_schema import ARG_SPECS, build_tools, effective_args
from app.tools.plan_call import (
    HANDLERS,
    Ctx,
    PlanError,
    _favorite_site_ids,
    _site_name,
    resolve_scope,
    run_tool,
)
from app.tools.render import render

MODEL_ID = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
MAX_TOOL_CALLS = 5
MAX_MODEL_CALLS = 7
MAX_HISTORY_TURNS = 3
APOLOGY = "죄송합니다. 질문을 정확히 처리하지 못했습니다. 대상이나 기간을 더 구체적으로 적어 다시 물어봐 주십시오."
# 모델(Bedrock) 호출이 실패하거나 시간 상한을 넘었을 때. 카드는 모델 없이 동작하므로 카드를 안내한다.
MODEL_DOWN = "죄송합니다. 지금 AI 응답이 원활하지 않아 답하지 못했습니다. 잠시 뒤 다시 물어봐 주시거나, 아래 '무엇을 물어볼 수 있나요'의 카드로 확인해 주십시오(카드는 AI 없이 바로 조회합니다)."
PARTIAL_NOTE = "죄송합니다. AI 응답이 원활하지 않아 여기까지만 확인했습니다. 나머지는 잠시 뒤 다시 물어봐 주십시오."


def time_budget_s() -> float:
    """질문 하나의 모델 호출 시간 상한(초). 넘으면 새 모델 호출을 하지 않는다. AGENT_TIME_BUDGET(기본 25)."""
    try:
        return float(os.environ.get("AGENT_TIME_BUDGET", "25"))
    except ValueError:
        return 25.0


@dataclass
class Trace:
    steps: list[dict[str, str]] = field(default_factory=list)

    def add(self, kind: str, stage: str, detail: str = "") -> None:
        self.steps.append({"kind": kind, "stage": stage, "detail": detail})


@dataclass
class AskInput:
    message: str
    history: list[dict[str, Any]] = field(default_factory=list)  # 직전 턴: {q, tool, args, result}
    sub: str | None = None
    username: str | None = None
    selected: str | None = None  # 화면에서 고른 대상 "사업장id:굴뚝번호" 또는 "사업장id"
    selection_changed: bool = False  # 직전 질문 뒤에 선택이 바뀌었나
    memory: list[str] = field(default_factory=list)  # 서버 대화 기록의 맥락 줄([직전 대상]·[앞서 본 대상], spec 323). 로컬은 비어 있다
    prev_target: tuple[str, str] | None = None  # 서버 기록의 직전 대상('사업장id:굴뚝번호', 이름). 있으면 두 후보 선택이 먼저 쓴다


@dataclass
class _Ledger:
    """한 질문에서 Bedrock이 한 일(활동 기록용): 호출마다 고른 도구·칸과 글, 토큰 합."""

    calls: list[dict[str, Any]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_cache: int = 0
    tokens_out: int = 0
    extra: list[dict[str, Any]] = field(default_factory=list)  # 모델이 아닌 Bedrock 호출(가드레일)


def bedrock_usage(results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    """도구 결과 안의 Bedrock 사용(법령 검색: 지식 기반 Retrieve·요약 모델·근거 가드레일). (기록 줄, 입력 토큰, 출력 토큰).
    자유 입력(ask)과 카드(main._card_usage)가 같은 형식으로 질의 기록에 남기려고 한곳에 둔다. 고정 답(fixed)은 호출이 없다."""
    rows, tin, tout = [], 0, 0
    for r in results:
        s = r.get("summary") or {}
        if r.get("tool") != "search_law" or not (s.get("retrieved") or s.get("model")):
            continue
        if s.get("retrieved"):
            rows.append({"purpose": "kb_retrieve", "status": s.get("status")})
        if s.get("model"):
            a, b = int(s.get("tokens_in") or 0), int(s.get("tokens_out") or 0)
            tin, tout = tin + a, tout + b
            rows.append({"purpose": "law_summary", "model": s["model"], "tokens_in": a, "tokens_out": b})
        if s.get("guarded"):
            rows.append({"purpose": "guardrail_output", "on": "law_summary"})
    return rows, tin, tout


def selected_label(db: Any, target: str | None) -> str | None:
    """화면에서 고른 대상의 이름. 없거나 DB에 없으면 None(없는 대상은 쓰지 않는다)."""
    if not target:
        return None
    sid, _, code = target.partition(":")
    name = _site_name(db, sid)
    if not name:
        return None
    return f"{name} 굴뚝 {code}" if code else f"{name}(사업장)"


def _context_block(inp: AskInput, db: Any, favorites: list[str], now: datetime) -> str:
    fav_ids = _favorite_site_ids(db, favorites) if favorites else []
    fav_names = [n for n in (_site_name(db, i) for i in fav_ids[:8]) if n]
    lines = [f"[현재 시각] {now:%Y-%m-%d}({'월화수목금토일'[now.weekday()]}) {now:%H:%M} (KST)", date_table(now), f"[즐겨찾기 사업장] {', '.join(fav_names) or '없음'}"]
    turns = [h for h in inp.history if isinstance(h, dict)][-MAX_HISTORY_TURNS:]
    label = selected_label(db, inp.selected)
    changed = " · 직전 질문 뒤에 새로 고름" if label and turns and inp.selection_changed else ""
    lines.append(f"[화면에서 선택한 대상] {label}{changed}" if label else "[화면에서 선택한 대상] 없음")
    lines += [m for m in inp.memory if isinstance(m, str) and m.strip()][:3]
    if turns:
        lines.append("[직전 대화]")
        for h in turns:
            q = mask_pii(str(h.get("q", "")))[:200]  # 저장을 끈 경우(로컬·스위치) 화면이 보낸 글이 그대로 온다: 모델에 보내기 전에 가린다(2026-12-03)
            call = f"(도구 {h['tool']} 호출 {json.dumps(h.get('args') or {}, ensure_ascii=False)[:300]}) " if h.get("tool") else ""
            lines += [f"  사용자: {q}", f"  모키: {call}결과: {mask_pii(str(h.get('result', '')))[:700]}"]
    else:
        lines.append("[직전 대화] 없음")
    return "\n".join(lines)


def _result_for_model(r: ToolResult) -> str:
    d = r.to_dict()
    body = {"status": d["status"], "title": d.get("title"), "summary": d.get("summary"), "rows": (d.get("rows") or [])[:10], "n_rows": len(d.get("rows") or []), "notices": d.get("notices"), "needs": d.get("needs")}
    return json.dumps(body, ensure_ascii=False, default=str)[:3500]


def _to_plan(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """모델의 호출을 실행 계획으로. 비운 칸은 스키마가 약속한 기본값으로 채운다(범위 전국, 기간·물질 등)."""
    return {"card": tool, "args": effective_args(tool, {k: v for k, v in args.items() if k != "then"})}  # 이어 보기(then)는 실행 계획(카드)의 칸이 아니다


DECISION_NOT_READY = (
    "AI 판정 상태(정상·주의·경고 등)와 판정 근거를 알려 드리는 기능은 아직 준비 중입니다. "
    "지금은 현재 값, 기준까지 여유, 추이, 값이 비어 있는 구간을 확인할 수 있습니다."
)


def _converse(client: Any, model_id: str, system: str, messages: list, tools: list, temp: float = 0.0) -> dict:
    """Converse 한 번. 시스템·도구 목록은 프롬프트 캐시(변하지 않는 앞부분)로 둔다. 캐시 설정이 거부되면 없이 다시 부른다."""
    base = {"modelId": model_id, "messages": messages, "inferenceConfig": {"maxTokens": 700, "temperature": temp}}
    cached = {"system": [{"text": system}, {"cachePoint": {"type": "default"}}], "toolConfig": {"tools": [*tools, {"cachePoint": {"type": "default"}}], "toolChoice": {"auto": {}}}}
    plain = {"system": [{"text": system}], "toolConfig": {"tools": tools, "toolChoice": {"auto": {}}}}
    try:
        return client.converse(**base, **cached)
    except Exception as e:  # noqa: BLE001
        if "cachePoint" not in str(e) and "cache" not in str(e).lower():
            raise
        return client.converse(**base, **plain)


def _cut(x: Any, n: int) -> str:
    t = str(x)
    return t if len(t) <= n else t[: n - 1] + "…"


def _args_for_log(args: dict[str, Any]) -> Any:
    """모델이 고른 칸(기록용). 너무 길면 잘라 문자열로 둔다."""
    raw = json.dumps(args, ensure_ascii=False, default=str)
    return args if len(raw) <= 300 else _cut(raw, 300)


def _row_preview(rows: list[dict[str, Any]], n: int = 5) -> list[str]:
    """어떤 답이 나갔는지 보려고 결과 표의 앞 n행을 한 줄씩 요약한다(값이 있는 칸만, 길이 제한)."""
    return [_cut(" | ".join(f"{k}={v}" for k, v in row.items() if v not in (None, "")), 160) for row in rows[:n]]


def _blocked_by(steps: list[dict[str, str]]) -> str | None:
    for s in steps:
        if s["detail"].startswith("차단"):
            return f"{s['kind']}:{s['detail'][3:].strip(': ')}"
        if s["stage"] == "출력 검사" and "막았습니다" in s["detail"]:
            return "code:leak_filter"
    return None


def _emit_ask_log(inp: AskInput, out: dict[str, Any] | None, led: _Ledger, ms: int, model_id: str, request_id: str, error: str | None = None) -> None:
    """질문 한 건의 기록 한 줄(agent_ask): 누가·언제·무슨 질문·Bedrock이 한 일·최종 답. 개인정보는 가리고 길이를 자른다."""
    out = out or {}
    results = out.get("results") or []
    law = next((r for r in results if r.get("tool") == "search_law" and (r.get("summary") or {}).get("model")), None)
    tokens_in = led.tokens_in + sum(int((r.get("summary") or {}).get("tokens_in") or 0) for r in results)
    tokens_out = led.tokens_out + sum(int((r.get("summary") or {}).get("tokens_out") or 0) for r in results)
    answer_status = out.get("status")
    # A의 현황판(spec 020 agent_daily)은 status=error를 '답변 오류'로 센다. 모델 실패로 답을 못 한 unavailable은 오류로 남긴다(FR-13 전과 같은 값).
    # 실제 답 상태는 answer_status 칸에 따로 둔다(partial은 일부라도 답했으므로 오류로 세지 않는다)
    status = "error" if (error or answer_status == "unavailable") else answer_status
    error = error or out.get("model_down")  # 모델 호출 실패·시간 상한 이유
    answer_by = "rag" if law else ("code" if results else ("model" if status in ("refused",) else "fixed"))
    emit(
        "agent_ask",
        request_id=request_id, sub=inp.sub, user=inp.username, status=status, answer_status=answer_status, error=error,
        blocked_by=_blocked_by((out.get("trace") or {}).get("steps", [])),
        question=_cut(mask_pii(normalize(inp.message)), 500),
        bedrock={"model": model_id, "calls": len(led.calls), "tokens_in": tokens_in, "tokens_cache_read": led.tokens_cache, "tokens_out": tokens_out,
                 "out": [{"n": c["n"], "tools": c["tools"], "text": c["text"]} for c in led.calls]},
        plan=out.get("plan"),
        compose={k: v for k, v in (out.get("lead") or {}).items() if k != "text"} or None,  # 연결 요약: by(model|template)·ms·errors
        tools=[{"tool": r.get("tool"), "status": r.get("status"), "rows": len(r.get("rows") or []), "preview": _row_preview(r.get("rows") or [])} for r in results],
        answer=_cut(mask_pii(out.get("text") or ""), 1500), answer_by=answer_by,
        steps=[f"{s['stage']}: {_cut(s['detail'], 90)}" for s in (out.get("trace") or {}).get("steps", [])][:16],
        ms=ms,
    )


def ask(inp: AskInput, **kw: Any) -> dict[str, Any]:
    """질문 하나를 처리하고, 끝나면(막힌 경우·오류 포함) 기록 한 줄을 남긴다. 기록이 실패해도 답은 막지 않는다."""
    t0, led, rid = time.perf_counter(), _Ledger(), uuid.uuid4().hex[:12]
    model_id = kw.get("model_id") or MODEL_ID
    try:
        out = _ask(inp, led=led, **kw)
    except Exception as e:
        try:
            _emit_ask_log(inp, None, led, int((time.perf_counter() - t0) * 1000), model_id, rid, error=type(e).__name__)
        except Exception:  # noqa: BLE001
            pass
        raise
    ms = int((time.perf_counter() - t0) * 1000)
    try:
        _emit_ask_log(inp, out, led, ms, model_id, rid)
    except Exception:  # noqa: BLE001
        pass
    # 대화 기록(spec 323)이 쓸 요약: 서버 응답 직전에 main.py가 떼어 낸다(화면으로 보내지 않는다)
    law, law_in, law_out = bedrock_usage(out.get("results") or [])
    # calls = 이 질문의 Bedrock 호출 전부(purpose: tool_choice·compose·kb_retrieve·law_summary·guardrail_input·guardrail_output). 토큰은 모델 호출 합
    out["_ledger"] = {"request_id": rid, "ms": ms, "tokens": {"in": led.tokens_in + law_in, "cache_read": led.tokens_cache, "out": led.tokens_out + law_out},
                      "calls": [*led.calls, *law, *led.extra]}
    return out


def _ask(inp: AskInput, *, led: _Ledger, db: Any, bedrock: Any, now: datetime, favorites: list[str], guardrail: Guardrail | None = None, docs: DocSearch | None = None, model_id: str = MODEL_ID) -> dict[str, Any]:
    t0 = time.perf_counter()
    tr = Trace()
    out: dict[str, Any] = {"status": "ok", "text": "", "results": [], "plan": None, "pick": None, "form": None, "trace": {"steps": tr.steps}}

    # ── 입력 ────────────────────────────────────────────────
    g = check_input(inp.message)
    masked = g.text != normalize(inp.message)
    tr.add("code", "입력", f"{len(inp.message)}자" + (" · 개인정보를 가렸습니다" if masked else "") + f" · 직전 대화 {min(len(inp.history), MAX_HISTORY_TURNS)}턴")
    # 로컬 가드 시험 모드: AGENT_GUARD_ONLY=1 입력 검사까지만(모델 호출 없음) · =aws 거기에 더해 정규식은 판정만 기록하고 막지 않아 AWS 가드레일까지 보낸다
    guard_mode = os.environ.get("AGENT_GUARD_ONLY")
    aws_only = guard_mode == "aws"
    # ① 정규식 가드
    if g.action == "BLOCK":
        if aws_only and g.reason not in ("empty", "too_long", "spam"):
            tr.add("regex", "정규식 가드", f"(시험) 차단했을 것: {g.reason} → 가드레일로 계속")
        else:
            tr.add("regex", "정규식 가드", f"차단: {g.reason}")
            guard_log("regex", "INPUT", "BLOCKED", g.reason, None, inp.sub, g.text)
            return {**out, "status": "blocked", "text": g.reply}
    elif g.action == "SMALLTALK":
        if aws_only:
            tr.add("regex", "정규식 가드", f"(시험) 잡담으로 처리했을 것: {g.reason} → 가드레일로 계속")
        else:
            tr.add("regex", "정규식 가드", f"잡담({g.reason}) → 모델 호출 없음")
            return {**out, "status": "smalltalk", "text": g.reply}
    else:
        tr.add("regex", "정규식 가드", "통과")

    # ② 가드레일 입력(가린 문장으로)
    if guardrail is None:
        tr.add("guardrail", "가드레일 입력", "건너뜀(꺼져 있음)")
    else:
        try:
            r = guardrail.check("INPUT", g.text)
            led.extra.append({"purpose": "guardrail_input", "action": "BLOCKED" if r.blocked else ("DETECTED" if r.hits else "NONE"), "ms": round(r.latency_ms)})
            if r.hits:
                guard_log("guardrail", "INPUT", "BLOCKED" if r.blocked else "DETECTED", ",".join(r.reasons), None, inp.sub, g.text, guardrail.version, r.latency_ms)
            tr.add("guardrail", "가드레일 입력", (f"차단: {', '.join(r.reasons)}" if r.blocked else (f"감지만: {', '.join(r.reasons)}" if r.hits else "통과")) + f" · {r.latency_ms:.0f}ms")
            if r.blocked:
                return {**out, "status": "blocked", "text": r.text_out}
        except Exception as e:  # noqa: BLE001 시간 초과·권한·네트워크: 읽기 답은 계속한다
            guard_log("guardrail", "INPUT", "ERROR", type(e).__name__, None, inp.sub, g.text)
            led.extra.append({"purpose": "guardrail_input", "action": "ERROR"})
            tr.add("guardrail", "가드레일 입력", f"호출 실패({type(e).__name__}) → 1차만으로 계속")

    # 로컬 가드 시험 모드(AGENT_GUARD_ONLY=1): 입력 검사(정규식·가드레일)까지만 돌고 모델을 부르지 않는다. 막히지 않았다는 사실만 보인다.
    if guard_mode in ("1", "aws"):
        tr.add("code", "가드 시험 모드", "입력 검사를 통과했습니다 → 모델 호출 생략")
        return {**out, "status": "ok", "text": "[가드 시험] 입력 검사를 통과했습니다. 모델은 호출하지 않았습니다."}

    # ── 모델이 도구를 고른다 ───────────────────────────────
    tools = build_tools()
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": _context_block(inp, db, favorites, now) + f"\n\n[질문] {g.text}"}]}]
    ctx = Ctx(db, now, favorites)
    done: dict[str, ToolResult] = {}
    model_calls = tool_calls = 0
    retried = False
    model_text = ""
    apology = False
    first_round = True

    model_down = ""  # 모델 호출 실패·시간 상한 이유(있으면 지금까지 받은 결과로 마친다)
    while model_calls < MAX_MODEL_CALLS:
        if model_calls and time.perf_counter() - t0 > time_budget_s():  # 새 호출 전에 남은 시간을 본다(답이 ALB·화면 한도에 걸리지 않게)
            model_down = f"시간 상한 {time_budget_s():g}초"
            tr.add("code", "시간 상한", f"{int(time.perf_counter() - t0)}초가 지나 모델을 더 부르지 않고 지금까지의 결과로 답함")
            break
        t1 = time.perf_counter()
        try:
            resp = _converse(bedrock, model_id, SYSTEM, messages, tools)
        except Exception as e:  # noqa: BLE001 요청 한도·권한·연결·시간 초과: 날것의 500 대신 안내(부분 결과가 있으면 함께)
            model_down = type(e).__name__
            led.calls.append({"n": model_calls + 1, "purpose": "tool_choice", "error": model_down, "tools": [], "text": ""})
            tr.add("bedrock", f"모델 호출 {model_calls + 1}", f"실패({model_down}) · {int((time.perf_counter() - t1) * 1000)}ms → " + ("받은 결과로 답함" if done else "안내 문장"))
            break
        model_calls += 1
        parts = resp["output"]["message"]["content"]
        calls = [{"tool": p["toolUse"]["name"], "args": p["toolUse"].get("input") or {}, "id": p["toolUse"]["toolUseId"]} for p in parts if "toolUse" in p]
        text = " ".join(p["text"] for p in parts if "text" in p).strip()
        public = [{"tool": c["tool"], "args": c["args"]} for c in calls]
        ms = int((time.perf_counter() - t1) * 1000)
        usage = resp.get("usage", {})
        shown = "; ".join(f"{c['tool']}({', '.join(f'{k}={v}' for k, v in c['args'].items())})" for c in public) or "도구 없이 글 답"
        led.calls.append({"n": model_calls, "purpose": "tool_choice", "tools": [{"tool": c["tool"], "args": _args_for_log(c["args"])} for c in public], "text": _cut(mask_pii(text), 300)})
        led.tokens_in += int(usage.get("inputTokens", 0))
        led.tokens_cache += int(usage.get("cacheReadInputTokens", 0))
        led.tokens_out += int(usage.get("outputTokens", 0))
        tr.add("bedrock", f"모델 호출 {model_calls}", f"{shown} · {ms}ms · 입력 {usage.get('inputTokens', '?')}토큰(캐시 {usage.get('cacheReadInputTokens', 0)})")

        problems = check_calls(public, g.text if first_round else "", text if first_round else "")
        if problems:
            tr.add("code", "호출 검사", "문제: " + " / ".join(problems)[:300] + (" → 다시 시도" if not retried else " → 사과"))
            if retried:
                if not calls and all(p == ASK_IN_TEXT_PROBLEM for p in problems):
                    tr.add("code", "호출 검사", "되묻는 글이 남았지만 거절·안내일 수 있어 사과 대신 그대로 보여 줌")
                    model_text = text
                    break
                apology = True
                break
            retried = True
            fb = "[시스템 검사 결과이며 사용자의 말이 아닙니다] 실행하지 않았습니다. 문제: " + " / ".join(problems) + " 질문의 뜻에 맞게 다시 판단하십시오. 맞는 도구가 없으면 도구 없이 짧게 이유만 말하십시오. 사과·감사·인사 없이 사용자에게 보낼 답만 쓰십시오."
            results = [{"toolResult": {"toolUseId": c["id"], "content": [{"text": fb}], "status": "error"}} for c in calls]
            messages += [{"role": "assistant", "content": parts}, {"role": "user", "content": results + ([] if calls else [{"text": fb}])}]
            continue
        if public:
            tr.add("code", "호출 검사", "통과")

        if not calls:
            model_text = text
            break
        first_round = False

        # ── 도구 실행 ───────────────────────────────────
        tool_msgs: list[dict[str, Any]] = []
        batch: list[ToolResult] = []  # 이번 차례에 실행한 결과
        stop = False
        for c in calls:
            key = json.dumps([c["tool"], c["args"]], sort_keys=True, ensure_ascii=False)
            if key in done:
                tool_msgs.append({"toolResult": {"toolUseId": c["id"], "content": [{"text": "같은 호출을 이미 했습니다."}], "status": "error"}})
                continue
            if tool_calls >= MAX_TOOL_CALLS:
                tr.add("code", "도구 호출 한도", f"{MAX_TOOL_CALLS}회에서 멈춤")
                stop = True
                break
            tool_calls += 1
            res = _run_tool(c["tool"], c["args"], inp, ctx, tr, out, docs=docs, guardrail=guardrail, question=g.text)
            if res is None:  # 폼으로 받는다 — 더 부르지 않고 끝낸다
                stop = True
                break
            done[key] = res
            batch.append(res)
            out["results"].append(res.to_dict())
            out.setdefault("plans", []).append(getattr(res, "_plan", None))  # 결과마다 실행 계획(법령·폼은 None)
            if out["plan"] is None:
                out["plan"] = _to_plan(c["tool"], c["args"])
            note = ""
            then = c["args"].get("then")
            if isinstance(then, dict) and res.status == "ok":  # 이어 보기: 목록의 N번째 굴뚝으로 다음 도구(모델을 다시 부르지 않는다)
                if tool_calls >= MAX_TOOL_CALLS:
                    tr.add("code", "이어 보기", f"도구 호출 한도({MAX_TOOL_CALLS}회)라 건너뜀")
                else:
                    nxt = _run_then(c["tool"], c["args"], then, res, ctx, tr)
                    if nxt is not None:
                        tool_calls += 1
                        done[key + "|then"] = nxt
                        batch.append(nxt)
                        out["results"].append(nxt.to_dict())
                        out.setdefault("plans", []).append(getattr(nxt, "_plan", None))
                        note = f"\n[이어 보기 {nxt.tool}: {nxt.status}] " + _result_for_model(nxt)[:1500]
            tool_msgs.append({"toolResult": {"toolUseId": c["id"], "content": [{"text": _result_for_model(res) + note}]}})
        if stop:
            break
        if any(r.status == "needs_input" for r in batch):
            tr.add("code", "추가 호출 판단", "사용자가 후보를 골라야 해서 여기서 멈춤")
            break
        if batch and all(r.status in ("ok", "unsupported") for r in batch):  # 미지원 안내도 고정 문장이라 모델을 다시 부르지 않는다
            tr.add("code", "추가 호출 판단", "결과가 모두 정상이라 모델을 다시 부르지 않음")
            break
        messages += [{"role": "assistant", "content": parts}, {"role": "user", "content": tool_msgs}]

    # ── 출력 ────────────────────────────────────────────────
    texts = list(dict.fromkeys(render(r) for r in done.values()))  # 같은 문장(같은 오류 등)은 한 번만
    needs = next((r for r in done.values() if r.status == "needs_input" and r.needs), None)
    if model_down:
        out["model_down"] = model_down  # 활동 로그 error 칸·화면 안내용
    if out["form"]:
        out["status"] = "form"
        texts = [out["form"]["message"], *texts]
    elif needs:
        out["status"], out["pick"] = "needs_input", {"plan": out["plan"], "message": needs.needs["message"], "options": needs.needs["options"]}
    elif model_down and not done:
        out["status"] = "unavailable"
        texts = [MODEL_DOWN]
    elif model_down:
        out["status"] = "partial"  # 부분 답변 + 사과(정책 1123)
        texts = [*texts, PARTIAL_NOTE]
    elif apology:
        out["status"] = "apology"
        texts = texts or [APOLOGY]
    elif not done:
        out["status"] = "refused" if model_text else "apology"
        texts = [model_text or APOLOGY]
    if out["status"] == "ok" and compose_eligible(list(done.values())):  # 여러 결과가 모두 정상이면 맨 위에 연결 요약(검사 탈락·실패면 코드 틀 한 줄)
        c = compose(bedrock, model_id, g.text, list(done.values()), db=db, guardrail=guardrail)
        if c.called:  # 시간 초과·실패로 코드 틀이 됐어도 호출은 했으므로 남긴다
            led.calls.append({"n": model_calls + 1, "purpose": "compose", "by": c.by, "tools": [], "text": _cut(mask_pii(c.text), 300), "tokens_in": c.tokens_in, "tokens_out": c.tokens_out})
            led.tokens_in += c.tokens_in
            led.tokens_out += c.tokens_out
        if c.guarded:
            led.extra.append({"purpose": "guardrail_output", "on": "compose"})
        tr.add("bedrock" if c.by == "model" or c.tokens_in else "code", "연결 요약", ("모델 요약 · " if c.by == "model" else "") + c.detail)
        out["lead"] = {"by": c.by, "text": c.text, "ms": c.ms, "errors": c.errors}  # 기록용(모델 요약 비율·탈락 이유·지연). 화면은 text만 쓴다
        texts = [c.text, *texts]
    final = "\n\n".join(t for t in texts if t)
    if out.get("used_selection") and done and not out["form"]:  # 선택을 암묵적으로 썼으면 밝힌다(규칙 3)
        final = f"화면에서 선택하신 {out['used_selection']} 기준으로 봤습니다.\n\n{final}"
    if not done and leaks_prompt(final, SYSTEM):
        tr.add("code", "출력 검사", "시스템 프롬프트를 옮긴 글을 막았습니다")
        final, out["status"] = LEAK_REPLY, "blocked"
    else:
        tr.add("code", "출력 검사", "시스템 프롬프트 유출 없음" + ("" if done else " · 모델 글 답"))

    # ③ 가드레일 출력: 모델이 쓴 글(거절·안내)만 검사한다. 도구 결과로 코드가 만든 문장은 지어낼 수 없고 실제 행은 표로 따로 보여서,
    #    근거 확인(GROUNDING·RELEVANCE)이 정상 답을 오탐한다(측정: 근거를 JSON으로 주면 0.06·0.44로 걸림) → 건너뛴다.
    #    근거 확인은 모델이 법령 조각을 요약해 쓰는 답(RAG 연결 뒤)에서 그 조각을 근거로 넘길 때 쓴다.
    if guardrail is None:
        tr.add("guardrail", "가드레일 출력", "건너뜀(꺼져 있음)")
    elif done:
        tr.add("guardrail", "가드레일 출력", "건너뜀(도구 결과로 코드가 만든 문장)")
    else:
        try:
            r3 = guardrail.check("OUTPUT", final)
            led.extra.append({"purpose": "guardrail_output", "on": "model_text", "action": "BLOCKED" if r3.blocked else ("DETECTED" if r3.hits else "NONE")})
            if r3.hits:
                action = "BLOCKED" if r3.blocked else ("MASKED" if r3.masked_only else "DETECTED")
                guard_log("guardrail", "OUTPUT", action, ",".join(r3.reasons), None, inp.sub, final, guardrail.version, r3.latency_ms)
            tr.add("guardrail", "가드레일 출력", (f"차단: {', '.join(r3.reasons)}" if r3.blocked else (f"감지: {', '.join(r3.reasons) or '개인정보 가림'}" if r3.hits else "통과")) + f" · {r3.latency_ms:.0f}ms")
            final = r3.text_out
        except Exception as e:  # noqa: BLE001
            guard_log("guardrail", "OUTPUT", "ERROR", type(e).__name__, None, inp.sub, final)
            tr.add("guardrail", "가드레일 출력", f"호출 실패({type(e).__name__}) → 그대로 보냄")

    law_in = sum(int((r.get("summary") or {}).get("tokens_in") or 0) for r in out["results"] if r.get("tool") == "search_law")
    law_out = sum(int((r.get("summary") or {}).get("tokens_out") or 0) for r in out["results"] if r.get("tool") == "search_law")
    n_bedrock = sum(1 for s in tr.steps if s["kind"] == "bedrock")
    tr.add("code", "요약", f"Bedrock {n_bedrock}회 · 입력 {led.tokens_in + law_in}토큰(캐시 읽기 {led.tokens_cache}) · 출력 {led.tokens_out + law_out}토큰 · 도구 {tool_calls}회 · {int((time.perf_counter() - t0) * 1000)}ms · 상태 {out['status']}")
    out["text"] = final
    out["result"] = out["results"][0] if out["results"] else None
    return out


def _known_args(known: Any, missing: list[str], card: str = "") -> dict[str, Any]:
    """request_form의 known(질문에서 사용자가 말한 값)을 폼 미리 채우기로. 아는 칸 이름의 단순 값만 받고, 빈 칸으로 물을 칸은 뺀다.
    화면은 이 값을 '고정'으로 보여 주고 빈 칸만 입력받는다."""
    if not isinstance(known, dict):
        return {}
    allowed = set(ARG_SPECS) | _card_slots(card)
    return {k: v for k, v in known.items() if k in allowed and k not in missing and isinstance(v, (str, int, float)) and not isinstance(v, bool) and v != ""}


def _card_slots(card: str) -> set[str]:
    """카드 전용 카드(비교·밤사이 등)의 칸 이름. 모델 도구 칸(ARG_SPECS)에 없는 칸(compare_by·since 등)도 폼에 고정으로 넘길 수 있게 한다."""
    from app.tools.catalog import load

    c = load().cards.get(card)
    return {s["slot"] for s in c["slots"]} if c else set()


def _prev_target(ctx: Ctx, history: list[dict[str, Any]]) -> tuple[str, str] | None:
    """직전 대화에서 다룬 굴뚝: ('사업장id:굴뚝번호', 이름). 화면 선택으로 본 것(args.target)도, 이름으로 부른 것도 받는다. 못 찾으면 None."""
    last = next((h for h in reversed(history) if isinstance(h, dict) and h.get("tool")), None)
    a = (last or {}).get("args") or {}
    target = str(a.get("target") or "")
    if ":" in target:  # 화면에서 고른 굴뚝으로 실행한 답(또는 카드). 이름 대신 그 대상을 그대로 쓴다
        label = selected_label(ctx.db, target)
        return (target, label) if label else None
    name = str(a.get("name") or "").strip()
    if not name or a.get("scope") not in ("stack_named", "site_named"):
        return None
    r = resolve_scope(ctx, {"scope": "stack_named", "name": name}, str(last["tool"]), want="stack")
    if isinstance(r, ToolResult) or not r.stack_key:
        return None
    rows = ctx.db.query("SELECT site_id, stack_code FROM ref.v_stack WHERE stack_key = %s", [r.stack_key])
    return (f"{rows[0]['site_id']}:{rows[0]['stack_code']}", r.label) if rows else None


def _two_way_pick(card: str, args: dict[str, Any], missing: list[str], inp: AskInput, ctx: Ctx, tr: Trace, out: dict[str, Any]) -> ToolResult | None:
    """'그 굴뚝'이 어느 쪽인지 정할 수 없을 때(새로 고른 대상과 직전 대화의 대상이 다르다): 폼 대신 두 후보 중 고르게 한다(카드는 최후의 수단).
    이름 사전이 아니라 구조로만 판단한다: 모델이 대상을 정하지 못해 폼을 불렀고, 새 선택과 직전 대상이 둘 다 있고 서로 다를 때만."""
    h = HANDLERS.get(card)
    label = selected_label(ctx.db, inp.selected)
    target_missing = any(m in ("name", "scope", "target") or "대상" in m or "굴뚝" in m for m in missing)  # 모델이 대상을 비웠다고 한 말(칸 이름은 모델마다 다르게 적는다)
    if h is None or h.want not in ("stack", "site") or not target_missing or not (label and inp.selection_changed and inp.history):
        return None
    prev = inp.prev_target or _prev_target(ctx, inp.history)
    if prev is None or prev[0] == str(inp.selected):
        return None
    known = _known_args(args.get("known"), missing, card)
    known.pop("name", None)
    known.pop("scope", None)
    out["plan"] = _to_plan(card, known)
    options = [{"id": prev[0], "label": f"{prev[1]} (아까 본 곳)"}, {"id": str(inp.selected), "label": f"{label} (방금 고른 곳)"}]
    tr.add("card", "후보 2개 선택", f"{card} · {options[0]['label']} / {options[1]['label']}")
    return ToolResult(card, "needs_input", needs={"slot": "target", "message": "어느 쪽을 볼까요?", "options": options})


def _run_tool(tool: str, args: dict[str, Any], inp: AskInput, ctx: Ctx, tr: Trace, out: dict[str, Any], *, docs: DocSearch | None = None, guardrail: Guardrail | None = None, question: str = "") -> ToolResult | None:
    """도구 하나 실행. 대상 이름이 필요한데 없으면 out["form"]을 채우고 None."""
    args = {k: v for k, v in args.items() if k != "then"}  # 이어 보기는 루프가 따로 실행한다
    if tool == "request_form":
        card = str(args.get("card") or "")
        missing = [str(m) for m in (args.get("missing") or [])]
        two = _two_way_pick(card, args, missing, inp, ctx, tr, out)
        if two is not None:
            return two
        tr.add("card", "폼 요청", f"{card} · 비어 있는 칸: {', '.join(missing) or '-'}")
        out["form"] = {"card": card, "args": _known_args(args.get("known"), missing, card), "missing": missing, "message": "아래 폼에서 빈 칸을 채워 주십시오."}
        return None
    if tool == "search_law":
        return _search_law(args, tr, docs, guardrail, question)
    if tool == "decision_status":  # E의 판정 결과(Decision History)가 연결되면 여기서 조회한다. 지금은 연결부만 두고 '준비 중'으로 안내한다.
        tr.add("card", "판정 상태 조회 요청(미지원)", f"대상 '{args.get('name') or '-'}'" + (f" · 물질 {args['pollutant']}" if args.get("pollutant") else ""))
        return ToolResult("decision_status", "unsupported", title="판정 상태", notices=[DECISION_NOT_READY])
    if tool not in HANDLERS:
        tr.add("code", "도구 실행", f"모르는 도구 {tool}")
        return ToolResult(tool, "error", notices=["지원하지 않는 도구입니다."])
    plan = _to_plan(tool, args)
    scope = plan["args"].get("scope")
    no_name = scope in ("stack_named", "site_named") and not str(plan["args"].get("name") or "").strip()
    if scope in ("stack_selected", "site_selected") or no_name:
        # 화면에서 고른 대상을 쓴다(모델이 *_selected를 골랐거나, 이름 칸을 비웠을 때의 안전장치). 고른 것이 없으면 폼으로 묻는다.
        label = selected_label(ctx.db, inp.selected)
        if label:
            sel = str(inp.selected)
            plan["args"]["target"] = sel.split(":", 1)[0] if scope == "site_selected" else sel
            plan["args"]["scope"] = "site_selected" if scope == "site_selected" else "stack_selected"
            plan["args"].pop("name", None)
            if out["plan"] is None:  # 화면에 돌려주는 계획에 실제로 본 대상을 남긴다: 다음 질문의 직전 대화가 '어느 굴뚝이었나'를 안다
                out["plan"] = {"card": tool, "args": dict(plan["args"])}
            out["used_selection"] = label
            tr.add("code", "대상", f"화면에서 선택한 대상 사용: {label}")
            no_name = False
        else:
            no_name = True
    if no_name:
        tr.add("card", "폼 요청", f"{tool} · 대상 이름이 없고 화면에서 선택한 대상도 없음")
        prefill = {k: v for k, v in args.items() if k not in ("scope", "name") and v not in (None, "")}
        out["form"] = {"card": tool, "args": prefill, "missing": ["name"], "message": "굴뚝이나 사업장 이름을 알려 주시거나, 아래 폼에서 대상을 골라 주십시오."}
        return None
    t = time.perf_counter()
    try:
        res = run_tool(tool, plan["args"], ctx)
    except PlanError as e:
        res = ToolResult(tool, "error", notices=[str(e)])
    n = len(res.rows or [])
    tr.add("db", f"도구 실행: {tool}", f"{res.status} · {n}행 · {int((time.perf_counter() - t) * 1000)}ms · 칸 {json.dumps(plan['args'], ensure_ascii=False)}")
    res._plan = {"tool": tool, "args": dict(plan["args"])}  # 실제로 실행한 계획(화면 선택으로 채운 대상 포함). 대화 기록의 '표 다시 보기'가 쓴다
    return res


def _run_then(src_tool: str, src_args: dict[str, Any], then: dict[str, Any], res: ToolResult, ctx: Ctx, tr: Trace) -> ToolResult | None:
    """이어 보기: 목록 결과(res)의 pick번째 굴뚝을 대상으로 then.tool을 실행한다. 행이 없거나 굴뚝 행이 아니면 None(건너뜀).
    대상은 모델이 아니라 코드가 결과 행에서 고른다(이름을 다시 해석하지 않는다)."""
    tool = str(then.get("tool") or "")
    pick = int(then.get("pick") or 1)
    rows = res.rows or []
    if tool not in HANDLERS:
        return None
    if len(rows) < pick:
        tr.add("code", "이어 보기", f"{src_tool} 결과가 {len(rows)}행이라 {pick}번째 굴뚝이 없어 건너뜀")
        return None
    row = rows[pick - 1]
    found = ctx.db.query("SELECT site_id, stack_code FROM ref.v_stack WHERE stack_key = %s", [row.get("stack_key")]) if row.get("stack_key") else []
    if not found:
        tr.add("code", "이어 보기", f"{src_tool}의 {pick}번째 행이 굴뚝이 아니어서 건너뜀")
        return None
    args: dict[str, Any] = {"scope": "stack_selected", "target": f"{found[0]['site_id']}:{found[0]['stack_code']}"}
    allowed = HANDLERS[tool].args
    pol = effective_args(src_tool, {k: v for k, v in src_args.items() if k != "then"}).get("pollutant")
    if pol and "pollutant" in allowed:
        args["pollutant"] = pol
    for k in ("period", "measure"):
        if then.get(k) and k in allowed:
            args[k] = then[k]
    plan = _to_plan(tool, args)
    t = time.perf_counter()
    try:
        out = run_tool(tool, plan["args"], ctx)
    except PlanError as e:
        out = ToolResult(tool, "error", notices=[str(e)])
    label = row.get("subject") or row.get("display_name") or plan["args"]["target"]
    tr.add("db", f"이어 보기: {tool}", f"{src_tool}의 {pick}번째 {label} → {out.status} · {len(out.rows or [])}행 · {int((time.perf_counter() - t) * 1000)}ms")
    out._plan = {"tool": tool, "args": dict(plan["args"])}
    return out


def run_law_card(card: str, args: dict[str, Any], docs: DocSearch | None, guardrail: Guardrail | None) -> ToolResult:
    """법령 카드 7개: 폼 값을 검색 요청으로 바꿔 `search_law`와 같은 길로 실행한다(모델이 도구를 고르지 않는다)."""
    from app.tools.law_cards import law_request
    from app.tools.law_fixed import fixed_answer

    req = law_request(card, args)
    if isinstance(req, str):
        return ToolResult(card, "error", notices=[req])
    fixed = fixed_answer(card, args)  # 상황과 무관한 공통 내용은 원문을 읽고 정리해 둔 답으로 바로 답한다(모델·검색 없음)
    if fixed is not None:
        return fixed
    # 조건형 카드(2026-12-03): 원문을 미리 찾아 둔 것으로 답한다. 조문·용어는 원문 그대로(모델 없음),
    # 배출허용기준·위반처분은 조건에 맞는 조각을 코드가 고르고 모델은 검색 없이 그 조각만 보고 요약한다. 못 하면 지금처럼 문서 검색
    from app.tools import law_excerpts as lx

    pre = lx.answer(card, args)
    if pre is not None:
        return pre
    ex = lx.excerpts_for(card, args)
    if ex:
        q = lx._question(card, args)
        if docs is None:
            return lx.verbatim(card, args, ex, "요약 모델이 연결되지 않아 원문만 보여 드립니다")
        try:
            ans = docs.answer_excerpts(lx.to_hits(ex), q)
        except Exception:  # noqa: BLE001 요약 실패: 원문 조각만
            return lx.verbatim(card, args, ex, "요약에 실패해 원문만 보여 드립니다")
        tr = Trace()
        tr.add("card", "원문 조각", f"미리 찾아 둔 원문 {len(ex)}조각(검색 없음)")
        return _law_result(ans, q, tr, guardrail, q, retrieved=False, title=q, extra_notes=[lx.PDF_NOTE] if card == "penalty" else [])
    return _search_law({"query": req.query, "pollutant": req.pollutant}, Trace(), docs, guardrail, req.question)


def _search_law(args: dict[str, Any], tr: Trace, docs: DocSearch | None, guardrail: Guardrail | None, question: str) -> ToolResult:
    """법령·문서 검색. 지식 기반(현행만)에서 찾아 근거 조각만으로 요약하고, 숫자·인용을 코드가 확인한다. 꺼져 있으면 요청만 기록한다."""
    q, pol = str(args.get("query") or ""), args.get("pollutant")
    tr.add("card", "법령 검색 요청", f"검색어 '{q}'" + (f" · 물질 {pol}" if pol else ""))
    if docs is None:
        tr.add("card", "문서 검색", "건너뜀(지식 기반에 연결되지 않음 — 서버에서 자동으로 켜짐)")
        return ToolResult("search_law", "unsupported", title="법령 검색", notices=[f"법령 검색은 이 환경에서 아직 연결되지 않았습니다. 요청은 기록했습니다: '{q}'"])
    try:
        ans = docs.search(q, pol, question)
    except Exception as e:  # noqa: BLE001 권한·시간 초과·지식 기반 오류
        tr.add("db", "문서 검색", f"실패({type(e).__name__})")
        return ToolResult("search_law", "error", title="법령 검색", summary={"retrieved": True, "status": "error"}, notices=["법령 검색에 실패했습니다. 잠시 뒤 다시 시도해 주십시오."])
    tr.add("db", "문서 검색", f"지식 기반(Titan V2 임베딩 · OpenSearch HYBRID) · 현행만 · {ans.n_hits}조각 · {ans.ms}ms")
    return _law_result(ans, q, tr, guardrail, question, retrieved=True, title=f"법령 검색: {q}")


def _law_result(ans: Any, q: str, tr: Trace, guardrail: Guardrail | None, question: str, *, retrieved: bool, title: str, extra_notes: list[str] | tuple = ()) -> ToolResult:
    """요약 답 → 결과: 경과 기록, 출력 가드레일(찾은 조각을 근거로), 표. 문서 검색과 미리 찾은 원문 조각(조건형 법령 카드)이 함께 쓴다."""
    if ans.model:
        tr.add("bedrock", "문서 요약", f"{ans.model.rsplit('.', 1)[-1]} · 입력 {ans.tokens_in}토큰 · 출력 {ans.tokens_out}토큰")
        tr.add("code", "숫자·인용 확인", "통과" if ans.status == "ok" else "실패 → 요약을 버리고 근거만 보여 줌")
    guarded = False
    if ans.summary and guardrail is not None:  # 모델이 쓴 글이므로 출력 가드레일을, 찾은 조각을 근거로 걸어 확인한다
        guarded = True  # 호출을 시도했다(실패해도 기록용으로 센다)
        try:
            r3 = guardrail.check("OUTPUT", ans.summary, grounding=ans.context, query=question)
            if r3.hits:
                guard_log("guardrail", "OUTPUT", "BLOCKED" if r3.blocked else ("MASKED" if r3.masked_only else "DETECTED"), ",".join(r3.reasons), "rag", None, ans.summary, guardrail.version, r3.latency_ms)
            tr.add("guardrail", "가드레일 출력(근거 확인)", (f"차단: {', '.join(r3.reasons)}" if r3.blocked else (f"감지만: {', '.join(r3.reasons) or '개인정보 가림'}" if r3.hits else "통과")) + f" · {r3.latency_ms:.0f}ms")
            if r3.blocked:
                ans.summary, ans.status = "", "unverified"
                ans.notes.append(BLOCKED_OUTPUT)
            else:
                ans.summary = r3.text_out
        except Exception as e:  # noqa: BLE001
            guard_log("guardrail", "OUTPUT", "ERROR", type(e).__name__, "rag", None, ans.summary)
            tr.add("guardrail", "가드레일 출력(근거 확인)", f"호출 실패({type(e).__name__}) → 그대로 보냄")
    elif ans.summary:
        tr.add("guardrail", "가드레일 출력(근거 확인)", "건너뜀(꺼져 있음)")
    cols = [col("n", "번호"), col("source", "근거"), col("pages", "쪽"), col("excerpt", "내용")]
    return ToolResult("search_law", "empty" if ans.status == "empty" else "ok", title=title, columns=cols, rows=ans.rows, summary={"text": compose_text(ans, q), "status": ans.status, "model": ans.model, "tokens_in": ans.tokens_in, "tokens_out": ans.tokens_out,
                                                                                                             "retrieved": retrieved, "guarded": guarded}, notices=[*ans.notes, *extra_notes])  # retrieved·guarded: 질의 기록용(bedrock_usage)


__all__ = ["AskInput", "ask"]
