"""자유 입력 처리: 입력 가드 → (가드레일 입력) → 모델이 도구를 고름 → 코드 검사 → 도구 실행 → 출력 검사 → (가드레일 출력).

흐름의 모든 단계를 trace.steps에 적어 돌려준다(화면의 '통과한 단계'에 그대로 보인다: 입력 · 가드 · 모델 · 검사 · 도구 · 출력).
정책(평가로 정함, specs/d-analytics/321-agent-card-tool-loop/spec.md '측정')
- 일반 데이터 조회(측정값·순위·초과·판정 등): 모델은 도구와 칸만 고른다. 계산·표·답 문장은 코드(도구·render.py)가 만든다.
  모델이 도구 없이 쓴 글은 사용자에게 보이지 않고 코드의 고정 문장(CANNOT_TEXT)으로 바뀐다.
- 법령(RAG, search_law·법령 카드): 지식 기반(또는 미리 찾아 둔 원문 조각)에서 찾은 근거만으로 모델이 요약한다(docs_search).
  요약은 숫자·인용을 코드가 근거와 대조하고, 출력 가드레일(근거 확인)을 거친다. 실패하면 요약을 버리고 근거 조각만 보인다.
  답 모양(2026-12-05): 결과마다 제목+한 문장, 기준 시각은 끝에 한 번. 맨 위 연결 요약(compose)·끝의 '질문에 없던 값' 줄은 쓰지 않는다.
- 모델이 물질을 정하지 않았으면 NOx로 답하고 꼬리 질문으로 '같은 조건으로 SOx 보기'를 준다(_sox_next, 12-05 결정).
- 코드 검사(guards.check_calls)에 걸린 호출은 다시 시키지 않는다. 전부 걸리면 사과, 일부면 그 호출만 빼고 짧게 사과한다(12-06).
- 도구 호출은 5회에서 자른다(넘은 호출은 실행하지 않고 상태 partial + 몇 건 못 했는지 안내). 같은 호출을 되풀이하지 않는다.
- 되물을 일은 폼으로 한다(request_form → 화면이 카드 폼을 채워서 연다). 이름이 모호하면 후보 선택(needs_input).
- 지식 기반에 연결되지 않은 환경(로컬)에서는 법령 검색을 요청만 기록하고 '연결 전'으로 답한다.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from app import targets
from app.activity_log import emit
from app.docs_search import DocSearch, compose_text
from app.guard import check_input, mask_pii, normalize
from app.guard_result import BLOCKED_OUTPUT
from app.guardrail import Guardrail, guard_log
from app.orch import coverage
from app.orch.fixups import basis_text, fix_calls
from app.orch.route import name_only_plan
from app.pricing import cost_usd_est
from app.prompt import SYSTEM
from app.tools.core import ToolResult, col, date_table, target_of
from app.tools.guards import (
    LEAK_REPLY,
    check_calls,
    leaks_prompt,
)
from app.tools.llm_schema import ARG_SPECS, build_tools, effective_args
from app.tools.plan_call import (
    HANDLERS,
    TOOLS,
    Ctx,
    PlanError,
    _favorite_site_ids,
    _site_name,
    run_tool,
)
from app.tools.render import render

MODEL_ID = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
MAX_TOOL_CALLS = 5
MAX_MODEL_CALLS = 7
MAX_HISTORY_TURNS = 30  # 12-09: 30턴까지(직전 3턴은 원문·칸·결과, 그 앞은 한 줄 흐름)
RECENT_FULL_TURNS = 3
APOLOGY = "죄송합니다. 이 질문은 처리하지 못했습니다."  # 단답(12-06): 실패·예외·형식 오류는 Bedrock을 더 부르지 않고 이 문장으로 끝낸다
# 모델(Bedrock) 호출이 실패하거나 시간 상한을 넘었을 때. 카드는 모델 없이 동작하므로 카드를 안내한다.
MODEL_DOWN = "죄송합니다. 지금 AI 응답이 원활하지 않습니다. 잠시 뒤 다시 물어보시거나 카드를 이용해 주십시오."
PARTIAL_NOTE = "죄송합니다. 여기까지만 확인했습니다."
LIMIT_NOTE = "한 번에 조회는 {max}건까지라 나머지 {n}건은 확인하지 못했습니다. 남은 것은 나눠서 물어 주십시오."
# 따로인 부분 중 일부만 실패(12-06): 된 부분은 답하고 안 된 부분만 짧게
PART_FAIL = "죄송합니다. 일부 질문은 처리하지 못했습니다."
PART_DOWN = "죄송합니다. 일부 질문은 AI 응답이 원활하지 않아 답하지 못했습니다."
# 연계(이어 보기 then): 앞 결과가 있어야 뒤를 보는 묶음이라 어느 단계든 실패하면 묶어서 사과 한 번
CHAIN_FAIL = "죄송합니다. 앞 결과에서 이어 볼 대상을 찾지 못해 답하지 못했습니다."
# 폼(12-06 결정): 대상을 몰라서 연 폼은 사과를 붙이고, 모델 도구에 없는 기능의 카드 폼은 안내만 한다
FORM_SORRY = "어느 굴뚝·사업장을 볼지 아래 폼에서 골라 주시거나 이름을 알려 주십시오."  # 질문은 알아들었고 대상만 필요하다(12-07: 사과 문구가 '이해 못함'처럼 읽혔다)
FORM_FILL = "아래 폼에서 빈 칸을 채워 주십시오."
DISPUTE_NOTE = "어느 부분이 다른지(굴뚝·시각·값) 알려 주시면 그 조건으로 다시 찾아보겠습니다."
FORM_CHOOSE = "아래 폼에서 볼 내용을 골라 주십시오. 기본값 그대로 [보기]를 눌러도 됩니다."
# 답할 수 없을 때의 문장(모델 cannot의 이유별). 모델 글은 사용자에게 보이지 않는다(2026-12-04 운영 분석: 검사 피드백·내부 규칙이 답으로 샘)
CANNOT_TEXT = {
    "out_of_scope": "굴뚝 측정값·AI 판정·대기 법령만 답할 수 있습니다.",
    "unsupported": "아직 지원하지 않는 조회입니다.",
    "unclear": "질문을 이해하지 못했습니다. 굴뚝 이름과 보고 싶은 것을 함께 적어 주십시오.",
    "abuse": "욕설 없이 다시 물어봐 주십시오.",
    "video": "영상 판정은 아직 준비 중입니다.",
    "sum": "합계는 지원하지 않습니다(농도를 더한 값은 의미가 없습니다).",
    "future": "아직 오지 않은 기간은 자료가 없고, AI 판정은 60분 앞까지만 봅니다.",  # 12-08: 앞날인지는 모델이 고른다(cannot why=future)
    "screen": "화면 사용법·메뉴 위치는 화면의 도움말에서 볼 수 있습니다. 측정값·AI 판정·법령은 여기서 물어보십시오.",  # 화면 문구를 옮겨 적지 않는다(12-09)
    # 배출량(농도 × 유량)은 유량 자료가 없다(12-07 감중: 배출량 질문에 농도 순위로 말없이 답함). 12-09: 낱말 정규식 대신 모델이 cannot(why=emission)
    "emission": "배출량(농도 × 유량)은 유량 자료가 없어 볼 수 없습니다. 농도(ppm)·기준 대비 %로는 볼 수 있습니다.",
}
EMISSION_NOTE = CANNOT_TEXT["emission"]


def _text_reply(text: str) -> str:
    """모델이 도구 없이 쓴 글 → 고정 문장(단일 경로·안전망). 글 자체는 기록에만 남는다."""
    return CANNOT_TEXT["unclear"]  # 12-08: 모델 글의 낱말로 범위 밖을 가리지 않는다(범위 밖은 모델이 cannot why=out_of_scope로 고른다)


def _cannot_card(card: str) -> dict | None:
    """cannot이 고른 가장 가까운 카드(빈 폼으로 연다). 카탈로그에 없으면 None."""
    try:
        from app.tools.catalog import load, prepare

        cat = load()
        c = cat.cards.get(card)
        if not c:
            return None
        nxt = prepare({"card": card, "args": {}}, cat)  # 화면 꼬리물기 카드와 같은 모양(누르면 빈 칸은 폼으로 받는다)
        return {"title": str(c.get("title") or card), "reason": "가까운 카드", "plan": {"card": nxt.card or card, "args": dict(nxt.card_args or {}), "version": cat.version}, "key": nxt.key}
    except Exception:  # noqa: BLE001 카드는 덤이다
        return None


def time_budget_s() -> float:
    """질문 하나의 모델 호출 시간 상한(초). 넘으면 새 모델 호출을 하지 않는다. AGENT_TIME_BUDGET(기본 25)."""
    try:
        return float(os.environ.get("AGENT_TIME_BUDGET", "25"))
    except ValueError:
        return 25.0


@dataclass
class Trace:
    steps: list[dict[str, str]] = field(default_factory=list)
    ms: list[int] = field(default_factory=list)  # 단계마다 질문을 받은 뒤 지난 시간(느린 곳을 찾는다)
    t0: float = field(default_factory=time.perf_counter)

    def add(self, kind: str, stage: str, detail: str = "") -> None:
        self.ms.append(int((time.perf_counter() - self.t0) * 1000))
        self.steps.append({"kind": kind, "stage": stage, "detail": detail})


@dataclass
class AskInput:
    message: str
    history: list[dict[str, Any]] = field(default_factory=list)  # 직전 턴: {q, tool, args, result}
    sub: str | None = None
    username: str | None = None
    selected: str | None = None  # 화면에서 고른 대상 "사업장id:굴뚝번호" 또는 "사업장id"
    selection_changed: bool = False  # 직전 질문 뒤에 선택이 바뀌었나
    memory: list[str] = field(default_factory=list)  # 서버 대화 기록의 맥락 줄([직전 대상]·[본 대상 순서]·[다시 본 표], spec 323). 로컬은 비어 있다
    prev_target: tuple[str, str] | None = None  # 서버 기록의 직전 대상('사업장id:굴뚝번호', 이름). 이 이름을 쓰면 해석 없이 그 대상으로
    shown_targets: dict[str, str] = field(default_factory=dict)  # 불러온 대화에서 다시 연 표의 정식 이름 → 대상 id(정확 매칭)
    prev_domain: str | None = None  # 직전 턴을 처리한 분야(오케스트레이션, spec 326). 분야 말 없는 이어지는 질문에 쓴다


@dataclass
class _Ledger:
    """한 질문에서 Bedrock이 한 일(활동 기록용): 호출마다 고른 도구·칸과 글, 토큰 합."""

    calls: list[dict[str, Any]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_cache: int = 0
    tokens_write: int = 0  # 캐시 쓰기(입력 토큰에 들어 있지 않다, 12-11)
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
            rows.append({"purpose": "law_summary", "model": s["model"], "tokens_in": a, "tokens_out": b,
                         "cache_read": int(s.get("tokens_cache_read") or 0), "cache_write": int(s.get("tokens_cache_write") or 0)})
        if s.get("guarded"):
            rows.append({"purpose": "guardrail_output", "on": "law_summary"})
    return rows, tin, tout


def _turns(inp: AskInput) -> list[dict]:
    """모델에게 보이는 직전 대화 턴. 번호표(T1…)도 이 턴들로 매긴다(맥락과 실행이 같은 번호를 보게)."""
    return [h for h in inp.history if isinstance(h, dict)][-MAX_HISTORY_TURNS:]


def _again(c: dict[str, Any], turns: list[dict], db: Any = None) -> dict[str, Any]:
    """again{set} → 직전 턴의 도구·칸에 바뀐 칸만 덮어쓴 호출. 거르기(filter)는 더한다. 이름(name)을 바꾸면 직전 대상 id(target)는 버린다.
    직전 호출이 화면 대상(stack_selected + target)이면 모델 도구 형식(이름 범위 + 이름)으로 바꾼다: 모델 도구는 target을 받지 않는다
    (12-07 운영: 굴뚝을 고른 뒤 '3일전꺼 줘볼래'가 '받지 않는 칸: target'으로 사과). 이름은 대상 짝(Known)으로 같은 굴뚝에 붙는다.
    직전 호출이 없으면 그대로 둔다(형식 검사가 '없는 도구'로 다시 고르게 한다)."""
    prev = next((h for h in reversed(turns) if h.get("tool") and h.get("tool") in TOOLS), None)
    if not prev:
        return c
    a = c.get("args") or {}
    new = dict(a.get("set") if isinstance(a.get("set"), dict) else {k: v for k, v in a.items() if k != "set"})
    args = {k: v for k, v in (prev.get("args") or {}).items()}
    if db is not None and args.get("target") and str(args.get("scope") or "").endswith("_selected"):
        args = targets.named_args(db, args)
    if isinstance(new.get("filter"), dict) and isinstance(args.get("filter"), dict):
        new["filter"] = {**args["filter"], **new["filter"]}
    if new.get("name") or new.get("region"):
        args.pop("target", None)
        args.pop("name", None)
    tool = str(new.pop("tool", "") or prev["tool"])
    return {**c, "tool": tool, "args": {**args, **new}}


def _context_block(inp: AskInput, db: Any, favorites: list[str], now: datetime) -> str:
    fav_ids = _favorite_site_ids(db, favorites) if favorites else []
    fav_names = [n for n in (_site_name(db, i) for i in fav_ids[:8]) if n]
    lines = [f"[현재 시각] {now:%Y-%m-%d}({'월화수목금토일'[now.weekday()]}) {now:%H:%M} (KST)", date_table(now), f"[즐겨찾기 사업장] {', '.join(fav_names) or '없음'} (사용자가 즐겨찾기·내 사업장·관심 굴뚝을 말할 때만 범위로 쓴다)"]
    turns = _turns(inp)
    lines += [m for m in inp.memory if isinstance(m, str) and m.strip()][:10]  # [지난 대화]·[직전 대상]·[본 대상 순서]·[다시 본 표](표마다 한 줄, 최대 3)
    ref = targets.refs_line(db, turns, inp.prev_target, inp.shown_targets)  # 대상 번호표(12-05): 모델은 이름 대신 번호를 쓴다
    if ref:
        lines.append(ref)
    older, recent = turns[:-RECENT_FULL_TURNS], turns[-RECENT_FULL_TURNS:]
    if older:  # 그 앞 턴: 결과 없이 한 줄 흐름(질문 → 도구 · 대상 · 기간 · 물질). 먼 결과에 끌려가지 않고 이름·흐름만 남긴다
        lines.append("[앞선 흐름]")
        for h in older:
            a = targets.named_args(db, h.get("args") or {})
            who = a.get("name") or a.get("region") or a.get("query") or a.get("scope") or ""
            flow = " · ".join(str(x) for x in (h.get("tool") or "도구 없음", who, a.get("period") or "", a.get("pollutant") or "") if x)
            lines.append(f"  {mask_pii(str(h.get('q', '')))[:80]} → {flow}")
    if recent:
        lines.append("[직전 대화]")
        for h in recent:  # 직전 턴: 질문 원문·호출 칸 전부(대상은 이름으로)·결과
            q = mask_pii(str(h.get("q", "")))[:500]  # 저장을 끈 경우(로컬·스위치) 화면이 보낸 글이 그대로 온다: 모델에 보내기 전에 가린다(2026-12-03)
            named = json.dumps(targets.named_args(db, h.get("args") or {}), ensure_ascii=False)
            if _open() and (h.get("args") or {}).get("target"):  # 진단 모드: 대상 id도 함께
                named += f" (대상 id {h['args']['target']})"
            call = f"(도구 {h['tool']} 호출 {named}) " if h.get("tool") else ""
            when = f"({h['day']}에 물음)" if h.get("day") else ""  # 불러온 지난 대화: 오늘이 아닌 턴에만 날짜(spec 323 보강)
            lines += [f"  사용자{when}: {q}", f"  모키: {call}결과: {mask_pii(str(h.get('result', '')))[:1500]}"]
    else:
        lines.append("[직전 대화] 없음")
    from app.time_words import time_hint

    hint = time_hint(inp.message)  # 질문 속 기간 말 → 칸(사실 한 줄, 12-06: '최근 5일'·'4일동안'을 3일로 뭉개던 것)
    if hint:
        lines.append(hint)
    from app.name_hint import name_hint

    names = name_hint(db, inp.message)  # 질문 속 이름 → 쓴 그대로 + 목록 후보(사실 한 줄, 12-06: '광잉 포스코'를 '포스코'로 줄여 부르던 것)
    if names:
        lines.append(names)
    return "\n".join(lines)


def _result_for_model(r: ToolResult) -> str:
    d = r.to_dict()
    body = {"status": d["status"], "title": d.get("title"), "summary": d.get("summary"), "rows": (d.get("rows") or [])[:10], "n_rows": len(d.get("rows") or []), "notices": d.get("notices"), "needs": d.get("needs")}
    return json.dumps(body, ensure_ascii=False, default=str)[:3500]


def _to_plan(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """모델의 호출을 실행 계획으로. 비운 칸은 스키마가 약속한 기본값으로 채운다(범위 전국, 기간·물질 등)."""
    return {"card": tool, "args": effective_args(tool, {k: v for k, v in args.items() if k != "then"})}  # 이어 보기(then)는 실행 계획(카드)의 칸이 아니다


def _last_tool(inp: Any) -> str | None:
    return next((str(h["tool"]) for h in reversed(inp.history or []) if isinstance(h, dict) and h.get("tool")), None)


def lag_note(results: Any, now: datetime) -> str:
    """지금까지 닿는 기간(끝이 최신 자료 시각을 넘는 기간: 지금·오늘·최근 N시간 등)을 답했는데, 최신 자료가 지금보다 LAG_NOTICE_HOURS 이상 늦으면 안내 한 줄.
    지난 기간(어제 등)만 답했으면 말하지 않는다. 평소 지연은 약 70분이다."""
    from app.tools.core import LAG_NOTICE_HOURS

    as_of = next((r.meta.as_of for r in results if r.meta and r.meta.as_of and r.meta.end and r.meta.end > r.meta.as_of), None)
    if as_of is None or now - as_of < timedelta(hours=LAG_NOTICE_HOURS):
        return ""
    hours = int((now - as_of).total_seconds() // 3600)
    return (f"자료 지연: 가장 최근 자료가 {as_of:%m-%d %H:%M} 측정분으로 지금({now:%H:%M})보다 {hours}시간 넘게 늦습니다. "
            "공개 자료(CleanSYS)가 늦게 들어오거나 보내지 않은 것일 수 있어, '지금' 값은 그 시각 기준입니다.")


def _last_target(inp: Any, db: Any) -> tuple[str, str] | None:
    """직전 대상(대상 id, name 칸에 쓸 이름): 서버 기록의 [직전 대상], 없으면 직전 턴들의 호출 대상(가장 최근). 막연한 리포트 폼의 범위 기본값(12-07)."""
    tid = str(inp.prev_target[0]) if inp.prev_target else next(
        (str((h.get("args") or {}).get("target")) for h in reversed(inp.history or []) if isinstance(h, dict) and (h.get("args") or {}).get("target")), "")
    name = targets.name_of(db, tid) if tid and db is not None else None
    return (tid, name) if name else None


def _pick_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """후보를 고르면 화면이 target만 넣어 /agent/card로 다시 보내는 계획. 질문(모델 도구)에서 나온 계획이라는 표시(via=ask)를 단다:
    카드 실행부는 이 계획을 카드 목록 검사 대신 모델 도구 그대로 실행한다(card_runner._run_asked).
    12-07 운영: 카드는 모델 도구보다 받는 범위가 좁아(사업장 이름 범위, 최근 값의 비율·최댓값, 중앙값, 지난 7일 등 152조합) 포스코 굴뚝을 고르면 '받지 않는 칸'."""
    return {**plan, "via": "ask"} if plan else plan




def _converse(client: Any, model_id: str, system: str, messages: list, tools: list, temp: float = 0.0, must_use_tool: bool = False, max_tokens: int = 700) -> dict:
    """Converse 한 번. 시스템·도구 목록은 프롬프트 캐시(변하지 않는 앞부분)로 둔다. 캐시 설정이 거부되면 없이 다시 부른다.
    must_use_tool: 도구 하나는 꼭 고르게 한다(toolChoice any). 분야 Agent는 글로 답하지 않고 도구나 pass를 고른다(spec 326)."""
    base = {"modelId": model_id, "messages": messages, "inferenceConfig": {"maxTokens": max_tokens, "temperature": temp}}
    if not tools:  # 답만 쓰는 호출: 도구가 없으니 조회를 더 부를 수 없다
        return client.converse(**base, system=[{"text": system}])
    choice = {"any": {}} if must_use_tool else {"auto": {}}
    cached = {"system": [{"text": system}, {"cachePoint": {"type": "default"}}], "toolConfig": {"tools": [*tools, {"cachePoint": {"type": "default"}}], "toolChoice": choice}}
    plain = {"system": [{"text": system}], "toolConfig": {"tools": tools, "toolChoice": choice}}
    try:
        return client.converse(**base, **cached)
    except Exception as e:  # noqa: BLE001
        if "cachePoint" not in str(e) and "cache" not in str(e).lower():
            raise
        return client.converse(**base, **plain)


def _card_plan(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """실행한 도구 호출 → 카드 목록의 계획. 도구 이름은 카탈로그 별칭이 받는다. 판정은 보기(view)에 따라 판정 상태·경고 원인 카드."""
    from app.tools.catalog import load

    args = dict(args)
    card = tool
    if tool == "decision_status":
        card = "alert_cause" if args.pop("view", None) == "cause" else "decision"
    return {"card": card, "args": args, "version": load().version}


def _next_card(res: ToolResult, db: Any) -> dict | None:
    """결과 하나에 대한 꼬리물기 카드(없거나 계획이 카드와 맞지 않으면 None, 답은 그대로)."""
    plan = getattr(res, "_plan", None)
    if not plan:
        return None
    try:
        from app.tools import catalog as cat_
        from app.tools.card_runner import follow_up

        prep = cat_.prepare(_card_plan(plan["tool"], plan["args"]))
        return follow_up(res, prep, frozenset(), db)
    except Exception:  # noqa: BLE001 다음 카드는 덤이다
        return None


def _open() -> bool:
    from app.orch import open_mode

    return open_mode()


def orch_enabled() -> bool:
    from app.orch import enabled

    return enabled()


def _orch_rules() -> list[str]:
    from app.orch.prompts import AGENTS, R_SUP

    return [R_SUP, *(r for r, _ in AGENTS.values())]


_DOMAIN_KO = {"data": "데이터", "decision": "판정", "law": "법령"}


def _recent_line(inp: AskInput) -> str:
    """Supervisor에게 주는 직전 맥락 한 줄: 분야 · 도구 · 대상. 직전 턴이 없으면 빈 글."""
    from app.orch.prompts import TOOL_DOMAIN
    from app.tools.catalog import load

    last = (inp.history or [])[-1] if inp.history else {}
    tool = str((last or {}).get("tool") or "")
    dom = inp.prev_domain or TOOL_DOMAIN.get(tool)
    if not (dom or tool or inp.prev_target):
        return ""
    title = ""
    if tool:
        try:
            cards = load().cards
            c = cards.get({"decision_status": "decision"}.get(tool, tool)) or next((x for x in cards.values() if x.get("tool") == tool), None)
            title = "법령 검색" if tool == "search_law" else str((c or {}).get("title") or tool)
        except Exception:  # noqa: BLE001
            title = tool
    parts = [_DOMAIN_KO.get(dom or "", ""), title, inp.prev_target[1] if inp.prev_target else ""]
    qs = _turns(inp)[-RECENT_FULL_TURNS:]  # 맥락 D: 직전 질문 원문도(무엇을 이어 묻는지 분야를 고르게)
    asked = " / ".join(f"{mask_pii(str(h.get('q', '')))[:120]} → {h.get('tool') or '도구 없음'}" for h in qs)
    return "[직전] " + " · ".join(p for p in parts if p) + (f"\n[직전 질문] {asked}" if asked else "")


def _domain_of_history(history: list[dict[str, Any]]) -> str | None:
    """로컬(서버 기록 없음): 화면이 보낸 직전 턴의 도구로 직전 분야를 짐작한다."""
    from app.orch.prompts import TOOL_DOMAIN

    for h in reversed(history or []):
        d = TOOL_DOMAIN.get(str((h or {}).get("tool") or ""))
        if d:
            return d
    return None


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


def is_abuse(out: dict[str, Any]) -> bool:
    """욕설로 막혔거나(가드레일 비속어·단어 목록) 모델이 욕설로 거절한 답인가(12-07: 반복되면 잠깐 멈춤)."""
    if (out.get("text") or "") == CANNOT_TEXT["abuse"]:
        return True
    steps = (out.get("trace") or {}).get("steps", [])
    return out.get("status") == "blocked" and any(s.get("detail", "").startswith("차단") and re.search(r"CUSTOM_WORDS|PROFANITY|INSULTS", s.get("detail", "")) for s in steps)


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
    cache_read = led.tokens_cache + sum(int((r.get("summary") or {}).get("tokens_cache_read") or 0) for r in results)
    cache_write = led.tokens_write + sum(int((r.get("summary") or {}).get("tokens_cache_write") or 0) for r in results)
    answer_status = out.get("status")
    # A의 현황판(spec 020 agent_daily)은 status=error를 '답변 오류'로 센다. 모델 실패로 답을 못 한 unavailable은 오류로 남긴다(FR-13 전과 같은 값).
    # 실제 답 상태는 answer_status 칸에 따로 둔다(partial은 일부라도 답했으므로 오류로 세지 않는다)
    status = "error" if (error or answer_status == "unavailable") else answer_status
    error = error or out.get("model_down")  # 모델 호출 실패·시간 상한 이유
    answer_by = out.get("answer_by") or ("rag" if law else ("code" if results else ("model" if status in ("refused",) else "fixed")))  # model: 답 쓰기(12-08)
    emit(
        "agent_ask",
        request_id=request_id, sub=inp.sub, user=inp.username, status=status, answer_status=answer_status, error=error,
        blocked_by=_blocked_by((out.get("trace") or {}).get("steps", [])),
        question=_cut(mask_pii(normalize(inp.message)), 500),
        bedrock={"model": model_id, "calls": len(led.calls), "tokens_in": tokens_in, "tokens_cache_read": cache_read, "tokens_cache_write": cache_write, "tokens_out": tokens_out,
                 "out": [{"n": c["n"], "tools": c["tools"], "text": c["text"]} for c in led.calls]},
        plan=out.get("plan"),
        compose={k: v for k, v in (out.get("lead") or {}).items() if k != "text"} or None,  # 연결 요약: by(model|template)·ms·errors
        tools=[{"tool": r.get("tool"), "status": r.get("status"), "rows": len(r.get("rows") or []), "preview": _row_preview(r.get("rows") or [])} for r in results],
        answer=_cut(mask_pii(out.get("text") or ""), 1500), answer_by=answer_by,
        steps=[f"{s['stage']}: {_cut(s['detail'], 90)}" for s in (out.get("trace") or {}).get("steps", [])][:16],
        steps_ms=(out.get("trace") or {}).get("ms", []),
        ms=ms,
        orch=out.get("orch"),  # 오케스트레이션(spec 326): 처리한 분야·분류 방식·넘기기. 단일 경로(AGENT_ORCH=0)면 없음
        cost_usd_est=cost_usd_est(tokens_in, tokens_out, cache_read, cache_write),  # 토큰 × Haiku 4.5 단가(추정, app/pricing.py)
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
    law_cache = [sum(int(x.get(k) or 0) for x in law) for k in ("cache_read", "cache_write")]
    out["_ledger"] = {"request_id": rid, "ms": ms, "tokens": {"in": led.tokens_in + law_in, "cache_read": led.tokens_cache + law_cache[0], "cache_write": led.tokens_write + law_cache[1],
                                                         "out": led.tokens_out + law_out},
                      "calls": [*led.calls, *law, *led.extra]}
    _summary_step(out, ms)
    return out


def _summary_step(out: dict[str, Any], ms: int) -> None:
    """흐름 맨 끝 한 줄: 모델 호출 수·토큰·도구 수·걸린 시간·상태·추정 비용(12-11: 반복형 경로에서 빠졌던 것을 모든 경로에 다시)."""
    tr, t = out.get("trace") or {}, out["_ledger"]["tokens"]
    if "steps" not in tr:
        return
    n_bedrock = sum(1 for x in tr["steps"] if x["kind"] == "bedrock")
    usd = cost_usd_est(t["in"], t["out"], t["cache_read"], t["cache_write"])
    tr["steps"].append({"kind": "code", "stage": "요약", "detail": f"Bedrock {n_bedrock}회 · 입력 {t['in']}토큰(캐시 읽기 {t['cache_read']}) · 출력 {t['out']}토큰 · "
                                                                f"도구 {len(out.get('results') or [])}회 · {ms}ms · 상태 {out.get('status')} · 약 ${usd:.4f}(추정)"})
    tr.setdefault("ms", []).append(ms)


def _ask(inp: AskInput, *, led: _Ledger, db: Any, bedrock: Any, now: datetime, favorites: list[str], guardrail: Guardrail | None = None, docs: DocSearch | None = None, model_id: str = MODEL_ID,
         load: Callable[[], dict[str, Any]] | None = None, filled: Any = None) -> dict[str, Any]:
    """load: 가드를 통과한 뒤 부르는 맥락 읽기(서버 기록). AskInput의 history·memory·prev_target·shown_targets·prev_domain을 돌려준다."""
    t0 = time.perf_counter()
    tr = Trace()
    out: dict[str, Any] = {"status": "ok", "text": "", "results": [], "plan": None, "pick": None, "form": None, "trace": {"steps": tr.steps, "ms": tr.ms}}

    # ── 입력 ────────────────────────────────────────────────
    from app import loop_agent

    if filled is not None:  # 폼을 채워 처음 질문을 이어 답한다(app/form_chain.py). 질문은 처음 물을 때 입력 검사를 통과했다
        tr.add("card", "폼 이어 답하기", f"채운 대상: {filled.name or '-'}")
        return loop_agent.run(g_text=inp.message, inp=inp, out=out, tr=tr, led=led, db=db, bedrock=bedrock, now=now, favorites=favorites,
                              docs=docs, guardrail=guardrail, model_id=model_id, t0=t0, filled=filled)

    # 반복형 에이전트에는 쓰는 도구가 없다: '조건을 바꿔서 다시 조회해줘'를 막던 tamper 규칙은 보지 않고 모델이 못 한다고 답한다(12-10)
    g = check_input(inp.message, skip=frozenset({"tamper"}) if loop_agent.enabled() else frozenset())
    masked = g.text != normalize(inp.message)
    tr.add("code", "입력", f"{len(inp.message)}자" + (" · 개인정보를 가렸습니다" if masked else ""))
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

    # 뜻 있는 글자(한글 음절·영문·숫자)가 없는 입력('ㅗ'·'ㅇㅇ'·'ㅂㅈㄷㄱ')은 모델을 부르지 않는다(12-04 운영: 검사 피드백이 답으로 샘)
    if not re.search(r"[가-힣A-Za-z0-9]", g.text):
        tr.add("code", "입력", "뜻 있는 글자가 없어 모델 호출 없이 안내")
        return {**out, "status": "refused", "text": CANNOT_TEXT["unclear"]}

    # ── 이전 대화(맥락)는 입력 가드·가드레일을 통과한 뒤에 불러온다(12-06: 막힐 질문으로 기록을 읽지 않는다) ──
    if load is not None:
        inp = replace(inp, **load())
    tr.add("code", "대화 불러오기", f"직전 대화 {min(len(inp.history), MAX_HISTORY_TURNS)}턴")

    if loop_agent.enabled():  # 반복형 에이전트(12-09, AGENT_LOOP=1): 모델이 결과를 보고 다음 도구를 고르고 답을 쓴다
        return loop_agent.run(g_text=g.text, inp=inp, out=out, tr=tr, led=led, db=db, bedrock=bedrock, now=now, favorites=favorites,
                              docs=docs, guardrail=guardrail, model_id=model_id, t0=t0)

    # ── 모델이 도구를 고른다 ───────────────────────────────
    tools = build_tools()
    ctx_text = _context_block(inp, db, favorites, now)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": ctx_text + f"\n\n[질문] {g.text}"}]}]
    ctx = Ctx(db, now, favorites, recent=list(dict.fromkeys(str(t).split(":", 1)[0] for _r, t, _l in targets.refs(db, _turns(inp), inp.prev_target, inp.shown_targets))))  # 이 대화에 나온 사업장(이름 후보 고르기, 12-06 결정 (가))
    done: dict[str, ToolResult] = {}
    from app.parts import Parts, num, result_ids

    pp = Parts()  # 여러 질문을 번호로(12-09): 번호별 답함·물어봄·못 함, 앞 단계 결과 → 다음 단계 대상
    no_poll: set[int] = set()  # 모델이 물질을 정하지 않은 결과(꼬리 질문으로 SOx를 준다)
    part_notes: list[str] = []  # 따로인 부분의 실패(된 부분은 답하고 이 줄을 붙인다)
    chain_failed = False  # 연계(이어 보기)가 끊겼다
    limit_skipped = 0  # 도구 호출 한도(MAX_TOOL_CALLS)로 실행하지 못한 호출 수
    model_calls = tool_calls = 0
    model_text = ""
    apology = False
    first_round = True

    model_down = ""  # 모델 호출 실패·시간 상한 이유(있으면 지금까지 받은 결과로 마친다)
    orch = None  # 오케스트레이션(spec 326, 기본. AGENT_ORCH=0이면 단일 경로): 도구 고르기 한 번을 Supervisor + 분야 Agent로 대신한다. 아래 검사·실행·답은 같다
    orch_followed = False
    if orch_enabled():
        from app.orch.graph import Orchestrator

        orch = Orchestrator(bedrock=bedrock, model_id=model_id, question=g.text, prev_domain=inp.prev_domain or _domain_of_history(inp.history), now=now, led=led, tr=tr, converse=_converse,
                            recent=_recent_line(inp), name_plan=name_only_plan(g.text, db),
                            has_history=_last_tool(inp) not in (None, "search_law"))  # 직전 답이 데이터·판정 답일 때만 '무슨 기준이야'를 기준 문장으로
    while model_calls < MAX_MODEL_CALLS:
        if model_calls and time.perf_counter() - t0 > time_budget_s():  # 새 호출 전에 남은 시간을 본다(답이 ALB·화면 한도에 걸리지 않게)
            model_down = f"시간 상한 {time_budget_s():g}초"
            tr.add("code", "시간 상한", f"{int(time.perf_counter() - t0)}초가 지나 모델을 더 부르지 않고 지금까지의 결과로 답함")
            break
        t1 = time.perf_counter()
        try:
            resp = orch.step(messages) if orch else _converse(bedrock, model_id, SYSTEM, messages, tools)
        except Exception as e:  # noqa: BLE001 요청 한도·권한·연결·시간 초과: 날것의 500 대신 안내(부분 결과가 있으면 함께)
            model_down = type(e).__name__
            if not orch:  # 오케스트레이터는 호출마다 스스로 기록한다
                led.calls.append({"n": model_calls + 1, "purpose": "tool_choice", "error": model_down, "tools": [], "text": ""})
            tr.add("bedrock", f"모델 호출 {model_calls + 1}", f"실패({model_down}: {_cut(str(e), 160)}) · {int((time.perf_counter() - t1) * 1000)}ms → " + ("받은 결과로 답함" if done else "안내 문장"))  # 메시지 앞부분도(12-05: 거부 사유를 몰랐다)
            break
        model_calls += 1
        parts = resp["output"]["message"]["content"]
        calls = [{"tool": p["toolUse"]["name"], "args": p["toolUse"].get("input") or {}, "id": p["toolUse"]["toolUseId"]} for p in parts if "toolUse" in p]
        pp.take(calls)
        for c in calls:
            if c["tool"] == "cannot" and pp.part_of(c["id"]):
                ca = c["args"]
                pp.fail(pp.part_of(c["id"]), str(ca.get("detail") or CANNOT_TEXT.get(str(ca.get("why") or "unclear"), CANNOT_TEXT["unclear"])))
        text = " ".join(p["text"] for p in parts if "text" in p).strip()
        cannot = next((c for c in calls if c["tool"] == "cannot"), None)
        basis_called = any(c["tool"] == "last_basis" for c in calls) or (orch is not None and orch.wants_basis)
        if basis_called and not basis_text(inp.history) and not [c for c in calls if c["tool"] not in ("last_basis", "cannot")]:  # 직전 답 없이 기준·시각을 물음('최신 값이 언제 거야?', 12-08): '지금'·최신 자료 설명으로
            basis_called = False
            if orch is not None:
                orch.wants_basis = False
            calls = [{"tool": "explain", "args": {"term": "now_lag"}, "id": "basis_now"}]
        if basis_called:
            out["basis"] = basis_text(inp.history) or "직전 답이 없어 기준을 말씀드릴 수 없습니다."
        calls = [c for c in calls if c["tool"] not in ("cannot", "last_basis")]
        if any(c["tool"] == "again" for c in calls):  # 이어지는 질문: 직전 호출 + 바뀐 칸(12-05)
            calls = [_again(c, _turns(inp), db) if c["tool"] == "again" else c for c in calls]
            tr.add("code", "이어 받기", "직전 호출에 바뀐 칸만 덮음: " + "; ".join(f"{c['tool']}({', '.join(f'{k}={v}' for k, v in c['args'].items())})" for c in calls)[:300])
        if calls and _open():  # 진단 모드: 코드 보정 없이 모델의 호출 그대로
            pass
        elif calls:  # 칸끼리의 정합성만 맞춘다(도구·고른 값은 바꾸지 않는다, app/orch/fixups.py)
            calls = coverage.clean_filters(calls, db)  # 지어낸 거르기 지역 값은 버린다
            fixed, _ = fix_calls(g.text, calls, {ctx_text, *(inp.memory or []), *(inp.shown_targets or {}), *([inp.prev_target[1]] if inp.prev_target else [])})
            changed = [(a, b) for a, b in zip(calls, fixed, strict=True) if a["tool"] != b["tool"] or a["args"] != b["args"]]
            if changed:
                tr.add("code", "칸 정합성", "; ".join(f"{a['tool']}→{b['tool']}({', '.join(f'{k}={v}' for k, v in b['args'].items())})" for a, b in changed)[:300])
                by_id = {c["id"]: c for c in fixed}
                parts = [{"toolUse": {**p["toolUse"], "name": by_id[p["toolUse"]["toolUseId"]]["tool"], "input": by_id[p["toolUse"]["toolUseId"]]["args"]}}
                         if "toolUse" in p and p["toolUse"]["toolUseId"] in by_id else p for p in parts]
            calls = fixed
            made = next((c for c in calls if c["tool"] == "cannot"), None)  # 보정이 만든 미지원(받을 수 없는 범위, fixups)
            if made:
                calls = [c for c in calls if c["tool"] != "cannot"]
                cannot = cannot or made
                if not calls:
                    out["cannot"] = {k: v for k, v in (cannot.get("args") or {}).items() if k in ("why", "card", "detail")}
        elif cannot:
            out["cannot"] = {k: v for k, v in (cannot.get("args") or {}).items() if k in ("why", "card", "detail")}
        if cannot and calls:  # 다른 부분은 조회하고 이 부분은 답할 수 없다(12-06): 된 부분 + 그 부분 사과
            part_notes.append("일부 질문: " + CANNOT_TEXT.get(str((cannot.get("args") or {}).get("why") or "unclear"), CANNOT_TEXT["unclear"]))
        public = [{"tool": c["tool"], "args": c["args"]} for c in calls]
        ms = int((time.perf_counter() - t1) * 1000)
        usage = resp.get("usage", {})
        shown = "; ".join(f"{c['tool']}({', '.join(f'{k}={v}' for k, v in c['args'].items())})" for c in public) or "도구 없이 글 답"
        if orch:  # 호출마다의 기록·토큰은 오케스트레이터가 남겼다
            tr.add("code", f"고른 도구 {model_calls}", f"{shown} · {ms}ms")
        else:
            led.calls.append({"n": model_calls, "purpose": "tool_choice", "tools": [{"tool": c["tool"], "args": _args_for_log(c["args"])} for c in public], "text": _cut(mask_pii(text), 300)})
            led.tokens_in += int(usage.get("inputTokens", 0))
            led.tokens_cache += int(usage.get("cacheReadInputTokens", 0))
            led.tokens_write += int(usage.get("cacheWriteInputTokens", 0))
            led.tokens_out += int(usage.get("outputTokens", 0))
            tr.add("bedrock", f"모델 호출 {model_calls}", f"{shown} · {ms}ms · 입력 {usage.get('inputTokens', '?')}토큰(캐시 {usage.get('cacheReadInputTokens', 0)})")

        def _probs(cs: list[dict], txt: str, first: bool = first_round) -> list[str]:
            ps = check_calls(cs, g.text if first else "", txt if first else "")
            return [p for p in ps if not p.startswith("request_form:")] if _open() else ps  # 진단 모드: 폼 검사는 끔

        bad = [c for c in calls if _probs([{"tool": c["tool"], "args": c["args"]}], "")]
        problems = _probs(public, text) if not calls else [p for c in bad for p in _probs([{"tool": c["tool"], "args": c["args"]}], "")]
        if problems and len(bad) < len(calls):  # 따로인 부분 중 일부만 틀림: 그 호출만 빼고 나머지는 답한다(12-06)
            tr.add("code", "호출 검사", "문제: " + " / ".join(problems)[:300] + " → 그 호출만 빼고 나머지 실행(모델 다시 안 부름)")
            for c in bad:
                if pp.part_of(c["id"]):
                    pp.fail(pp.part_of(c["id"]), "도구 칸이 맞지 않아 조회하지 못했습니다(" + "; ".join(_probs([{"tool": c["tool"], "args": c["args"]}], ""))[:120] + ")")
            calls = [c for c in calls if c not in bad]
            public = [{"tool": c["tool"], "args": c["args"]} for c in calls]
            part_notes.append(PART_FAIL)
        elif problems:  # 전부 틀림(또는 도구 없이 글): 모델을 다시 부르지 않고 사과로 끝낸다(12-06 결정: 틀림·예외·도구 없음은 Bedrock 없이 단답)
            tr.add("code", "호출 검사", "문제: " + " / ".join(problems)[:300] + " → 사과(모델 다시 안 부름)")
            apology = True
            break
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
        for step, c in enumerate(calls, 1):
            part = pp.part_of(c["id"])
            pp.step_part[step] = part
            src_step = pp.from_of(c["id"])
            if src_step:  # 앞 단계 결과 전체를 대상으로(12-09)
                st_, src = pp.source(src_step)
                if st_ == "asked":  # 앞 단계가 폼을 기다린다: 이 단계는 폼 값이 오면 이어 한다
                    pp.wait(part, pp.step_part.get(src_step))
                    pp.pending.append({"part": part, "tool": c["tool"], "args": c["args"], "from_part": pp.step_part.get(src_step)})
                    tr.add("code", "단계 연결", f"{c['tool']}: 앞 단계({src_step})가 폼을 기다려 남겨 둠")
                    continue
                ids = result_ids(src, "앞 단계") if (src is not None and src.status == "ok") else None
                if not ids:
                    pp.fail(part, "앞 단계 결과에 이어 쓸 사업장·굴뚝이 없어 이어서 하지 못했습니다." if src is not None else "앞 단계가 실행되지 않아 이어서 하지 못했습니다.")
                    tr.add("code", "단계 연결", f"{c['tool']}: 앞 단계({src_step}) 결과가 없어 건너뜀")
                    continue
                c = {**c, "args": {**{k: v for k, v in c["args"].items() if k not in ("scope", "name", "region", "target")}, "ids": ids}}
                tr.add("code", "단계 연결", f"{c['tool']}: 앞 단계({src_step}) 결과 {ids['label']}을(를) 대상으로")
            key = json.dumps([c["tool"], c["args"]], sort_keys=True, ensure_ascii=False)
            if key in done:
                tool_msgs.append({"toolResult": {"toolUseId": c["id"], "content": [{"text": "같은 호출을 이미 했습니다."}], "status": "error"}})
                continue
            if tool_calls >= MAX_TOOL_CALLS:
                left = len([x for x in calls[calls.index(c):] if json.dumps([x["tool"], x["args"]], sort_keys=True, ensure_ascii=False) not in done])
                limit_skipped += left  # 한도로 못 한 호출(12-08 검토: 앞 5개만 답하고 상태가 ok라 전부 본 것처럼 보였다)
                tr.add("code", "도구 호출 한도", f"{MAX_TOOL_CALLS}회에서 멈춤 · 실행하지 못한 호출 {left}개")
                stop = True
                break
            tool_calls += 1
            res = _run_tool(c["tool"], c["args"], inp, ctx, tr, out, docs=docs, guardrail=guardrail, question=g.text)
            if res is None and part:  # 번호 질문: 이 부분만 폼으로 묻고 나머지 부분은 계속(12-09). 질문이 하나뿐이면 예전처럼 이 폼이 답
                pp.ask(part, dict(out["form"] or {}))
                pp.step_res[step] = None
                continue
            if res is None:  # 폼으로 받는다 — 더 부르지 않고 끝낸다
                stop = True
                break
            pp.step_res[step] = res
            if part and res.status == "needs_input" and res.needs:
                np_ = getattr(res, "_plan", None)
                pp.ask(part, {"pick": {"plan": _pick_plan(_to_plan(np_["tool"], np_["args"]) if np_ else _to_plan(c["tool"], c["args"])), "message": res.needs["message"], "options": res.needs["options"]}})
            elif part and res.status in ("error", "unsupported"):
                pp.fail(part, " ".join(res.notices) or "처리하지 못했습니다.")
            else:
                pp.ok(part, res)
            done[key] = res
            batch.append(res)
            out["results"].append(res.to_dict())
            out.setdefault("plans", []).append(getattr(res, "_plan", None))  # 결과마다 실행 계획(법령·폼은 None)
            if out["plan"] is None:
                out["plan"] = _to_plan(c["tool"], c["args"])
                plan_set_here = True
            else:
                plan_set_here = False
            note = ""
            then = c["args"].get("then")
            if isinstance(then, dict) and res.status != "needs_input":  # 이어 보기(연계): 목록의 N번째 굴뚝으로 다음 도구(모델을 다시 부르지 않는다)
                nxt = None
                if res.status != "ok":
                    tr.add("code", "이어 보기", f"앞 결과가 {res.status}라 이어 볼 대상이 없음")
                elif tool_calls >= MAX_TOOL_CALLS:
                    tr.add("code", "이어 보기", f"도구 호출 한도({MAX_TOOL_CALLS}회)라 건너뜀")
                else:
                    nxt = _run_then(c["tool"], c["args"], then, res, ctx, tr)
                    if nxt is not None:
                        tool_calls += 1
                if nxt is not None and nxt.status in ("ok", "empty", "needs_input"):
                    done[key + "|then"] = nxt
                    batch.append(nxt)
                    out["results"].append(nxt.to_dict())
                    out.setdefault("plans", []).append(getattr(nxt, "_plan", None))
                    note = f"\n[이어 보기 {nxt.tool}: {nxt.status}] " + _result_for_model(nxt)[:1500]
                else:  # 연계가 끊겼다: 앞 결과만으로는 물은 것이 아니므로 앞 결과도 빼고 묶어서 사과 한 번(12-06)
                    chain_failed = True
                    done.pop(key, None)
                    batch.remove(res)
                    out["results"].pop()
                    out["plans"].pop()
                    if plan_set_here:
                        out["plan"] = None
                    tr.add("code", "이어 보기", "연계가 끊겨 앞 결과도 빼고 묶어서 사과")
                    tool_msgs.append({"toolResult": {"toolUseId": c["id"], "content": [{"text": "연계 실패"}], "status": "error"}})
                    continue
            tool_msgs.append({"toolResult": {"toolUseId": c["id"], "content": [{"text": _result_for_model(res) + note}]}})
            if not c["args"].get("pollutant") and c["tool"] in TOOLS and "pollutant" in TOOLS[c["tool"]].args and c["tool"] not in NO_SOX_NEXT:
                no_poll.add(id(res))  # 모델이 물질을 말하지 않음 → 기본값 NOx로 답했다
        if stop:
            break
        if any(r.status == "needs_input" for r in batch):
            tr.add("code", "추가 호출 판단", "사용자가 후보를 골라야 해서 여기서 멈춤")
            break
        if orch and not orch_followed and orch.wants_follow(public):  # 이름 찾기 결과를 보고 그 Agent가 한 번만 더 고른다(spec 326 R1)
            orch_followed = True
            tr.add("code", "한 번 더 고르기", "중간 도구(이름 찾기) 결과를 보고 그 Agent가 다시 고름")
            messages += [{"role": "assistant", "content": parts}, {"role": "user", "content": tool_msgs}]
            continue
        # 결과가 정상·빈 결과·미지원·오류 어느 쪽이든 최종이다(12-06: 오류 결과를 모델에게 넘겨 다시 부르지 않는다. 오류는 도구의 고정 안내로 단답)
        tr.add("code", "추가 호출 판단", "결과가 " + ("모두 정상이라" if all(r.status in ("ok", "empty", "unsupported") for r in batch) else "오류를 포함해 도구 안내로") + " 끝냄(모델 다시 안 부름)")
        break

    # ── 출력 ────────────────────────────────────────────────
    if orch:
        out["orch"] = orch.evidence()  # 기록: 분야·분류 방식·넘기기(evidence.orch, 다음 턴의 직전 분야)
    texts = list(dict.fromkeys(render(r) for r in done.values()))  # 같은 문장(같은 오류 등)은 한 번만
    needs = next((r for r in done.values() if r.status == "needs_input" and r.needs), None)
    if pp.active():  # 번호 답(12-09): ①②… 순서로 답함·물어봄(번호 폼)·못 함(이유)
        texts, pforms, psum = pp.render(render)
        out["parts"] = psum
        needs, out["form"] = None, None
        if pforms:
            out["forms"] = pforms
        if pp.pending:
            out["pending"] = pp.pending
        part_notes[:] = [n for n in part_notes if n != PART_FAIL and not n.startswith("일부 질문")]  # 번호 답이 부분마다 말한다
        tr.add("code", "번호 답", ", ".join(f"{num(x['part'])} {x['status']}" for x in psum))
    if model_down:
        out["model_down"] = model_down  # 활동 로그 error 칸·화면 안내용
    if out.get("parts"):
        st_all = {x["status"] for x in out["parts"]}
        out["status"] = "form" if out.get("forms") else ("refused" if st_all == {"failed"} else ("partial" if "failed" in st_all or "waiting" in st_all else "ok"))
        if out["status"] == "refused":
            done = {}
        if out.get("forms"):  # 번호 폼을 모르는 화면도 첫 폼은 보이게(예전 칸 form·pick에도 담는다)
            first = out["forms"][0]
            if first.get("pick"):
                out["status"], out["pick"] = "needs_input", first["pick"]
            else:
                out["form"] = {k: first[k] for k in ("card", "args", "missing", "message") if k in first}
    elif out["form"]:
        out["status"] = "form"
        texts = [out["form"]["message"], *texts]
    elif needs:
        np_ = getattr(needs, "_plan", None)  # 후보를 물은 그 도구의 계획(12-04 운영: 찾기→값 조회에서 찾기 계획을 보내 고르면 오류)
        if np_:
            out["plan"] = _to_plan(np_["tool"], np_["args"])
        out["plan"] = _pick_plan(out["plan"])
        out["status"], out["pick"] = "needs_input", {"plan": out["plan"], "message": needs.needs["message"], "options": needs.needs["options"]}
    elif model_down and not done:
        out["status"] = "unavailable"
        texts = [MODEL_DOWN]
    elif model_down:
        out["status"] = "partial"  # 부분 답변 + 사과(정책 1123)
        texts = [*texts, PARTIAL_NOTE]
    elif limit_skipped and done:  # 호출 한도로 일부만 실행: 부분 답변임을 상태와 문장으로 밝힌다(12-08 검토)
        out["status"] = "partial"
        part_notes.append(LIMIT_NOTE.format(n=limit_skipped, max=MAX_TOOL_CALLS))
    elif apology:
        out["status"] = "apology"
        texts = texts or [APOLOGY]
    elif not done and out.get("basis"):  # 직전 답의 기준만 물었다(모델이 last_basis): 기록으로 답한다
        out["status"], out["meta_answer"], texts = "ok", True, [out["basis"]]
    elif not done and out.get("cannot"):  # 답할 수 없음: 문장은 코드가(모델 글은 보이지 않는다, 12-04 운영 분석)
        why = str(out["cannot"].get("why") or "unclear")
        out["status"], texts = "refused", [str(out["cannot"].get("detail") or "") or CANNOT_TEXT.get(why, CANNOT_TEXT["unclear"])]  # 조회 칸을 못 하는 이유는 코드가 쓴 그대로(12-09)
        card = str(out["cannot"].get("card") or "")
        if why in ("unsupported", "unclear") and card:
            out["next"] = _cannot_card(card)
    elif not done:
        out["status"] = "refused" if model_text else "apology"
        texts = [_text_reply(model_text) if model_text else APOLOGY]  # 모델 글은 그대로 보이지 않는다(지적 대꾸·내부 규칙이 샜다)
    if done and out.get("basis"):
        texts = [out["basis"], *texts]
    if orch is not None:  # 다른 Agent는 답했는데 실패·cannot인 부분(12-06)
        part_notes += ["일부 질문: " + CANNOT_TEXT.get(w, CANNOT_TEXT["unclear"]) for w in orch.part_cannot] + ([PART_DOWN] if orch.part_errors else [])
        if orch.part_dropped and done and PART_FAIL not in part_notes:  # 자기 분야 밖 도구라 뺀 호출(12-06)
            part_notes.append(PART_FAIL)
    if not done and chain_failed and out["status"] in ("ok", "apology"):  # 연계만 물었고 실패: 묶어서 사과 한 번
        out["status"], texts = "apology", [CHAIN_FAIL]
    elif chain_failed:
        part_notes.append(CHAIN_FAIL)
    lag = lag_note(done.values(), now) if done else ""
    if lag:
        part_notes.append(lag)  # 자료가 실제 시각보다 2시간 이상 늦다(12-07 결정: 공개 API가 늦게·안 보낼 수 있다)
    texts = _one_footer(_no_repeated_title(texts))  # 같은 제목(NOx·SOx 두 결과)은 한 번, 기준 시각이 같으면 끝에 한 번만
    if done and part_notes and out["status"] in ("ok", "partial"):
        notes = list(dict.fromkeys(part_notes))
        tail = [texts.pop()] if texts and _FOOT.search("\n" + texts[-1]) else []
        texts = [*texts, *notes, *tail]
    if out["status"] == "ok" and done:  # 꼬리물기 카드 1장(카드 경로와 같은 규칙). 12-04 점검: 자유 입력 답에는 다음 카드가 없었다
        first = next(iter(done.values()))
        sox = id(first) in no_poll and not _POLL_SAID.search(g.text)  # 사용자가 물질을 말했으면(모델이 칸을 비웠어도) SOx를 권하지 않는다
        out["next"] = (_sox_next(first) if sox else None) or _next_card(first, db)
    final = "\n\n".join(t for t in texts if t)
    final = _write_answer(final, g.text, done, part_notes, out, led, tr, bedrock, model_id)  # 12-08 B-2: 켜져 있으면 모델이 쓴 답 글(실패면 코드 문장 그대로)
    if not done and (leaks_prompt(final, SYSTEM) or (orch is not None and any(leaks_prompt(final, r) for r in _orch_rules()))):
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

    out["text"] = final
    out["result"] = out["results"][0] if out["results"] else None
    return out


_FOOT = re.compile(r"\n(\d{4}-\d{2}-\d{2} \d{2}:\d{2} (?:측정분|판정) 기준[^\n]*)$")


def _write_answer(code_text: str, question: str, done: dict, part_notes: list[str], out: dict, led: _Ledger, tr: Trace, bedrock: Any, model_id: str) -> str:
    """답 쓰기(I, app/answer_writer.py). 쓰면: 모델 글 + 결과의 안내 문구·부분 안내(코드가 그대로) + 기준 시각 줄. 못 쓰면 코드 문장 그대로."""
    from app import answer_writer

    results = list(done.values())
    if not (results and answer_writer.enabled() and out["status"] in ("ok", "partial") and not out.get("form") and not out.get("pick") and not out.get("parts") and answer_writer.wants(results)):
        return code_text
    try:
        w = answer_writer.write(bedrock, answer_writer.model_for(model_id), question, results)
    except Exception as e:  # noqa: BLE001 모델 실패: 코드 문장으로(다시 부르지 않는다)
        tr.add("bedrock", "답 쓰기", f"실패({type(e).__name__}) → 코드 문장")
        return code_text
    led.calls.append({"n": len(led.calls) + 1, "purpose": "answer_write", "tools": [], "text": _cut(mask_pii(w["raw"]), 300), **({"problem": w["problem"]} if w["problem"] else {})})
    led.tokens_in += w["tokens_in"]
    led.tokens_cache += w["tokens_cache"]
    led.tokens_out += w["tokens_out"]
    tr.add("bedrock", "답 쓰기", f"{w['model'].rsplit('.', 1)[-1]} · 입력 {w['tokens_in']}토큰(캐시 {w['tokens_cache']}) · 출력 {w['tokens_out']}토큰 · {w['ms']}ms"
           + (f" · 검사 실패({w['problem']}) → 코드 문장" if w["problem"] else " · 검사 통과"))
    if not w["text"]:
        return code_text
    notes = list(dict.fromkeys([n for r in results for n in r.notices] + part_notes))
    foot = _FOOT.search("\n" + code_text)
    out["answer_by"] = "model"
    return "\n\n".join([w["text"], *notes, *([foot.group(1)] if foot else [])])


def _no_repeated_title(texts: list[str]) -> list[str]:
    """바로 앞 결과와 제목(첫 줄)이 같으면 뒤 결과의 제목을 뗀다(물질 둘을 보여 줄 때 같은 굴뚝 이름이 두 번 나왔다, 12-05)."""
    out: list[str] = []
    prev = None
    for t in texts:
        head, _, rest = t.partition("\n")
        out.append(rest if rest and head == prev else t)
        prev = head
    return out


def _one_footer(texts: list[str]) -> list[str]:
    """결과마다 붙는 기준 시각 줄이 모두 같으면 각 결과에서 떼고 끝에 한 번(12-05: 같은 시각이 답마다 되풀이됐다)."""
    feet = [m.group(1) if (m := _FOOT.search(t)) else None for t in texts]
    got = [f for f in feet if f]
    if len(got) < 2 or len(set(got)) != 1:
        return texts
    return [_FOOT.sub("", t) if f else t for t, f in zip(texts, feet, strict=True)] + [got[0]]


# 물질을 말하지 않았을 때 SOx 꼬리 질문을 주지 않는 도구(판정·예측은 물질 없이 모두를 보고, 리포트는 원래 둘 다)
_POLL_SAID = re.compile(r"nox|sox|질소|황산|아황산", re.I)  # 물질 이름(정해진 낱말 목록)
NO_SOX_NEXT = frozenset({"decision_status", "forecast", "period_report", "month_card", "search_law", "request_form", "explain"})


def _sox_next(res: ToolResult) -> dict | None:
    """물질을 말하지 않아 NOx로 답한 결과의 꼬리 질문: 같은 조건으로 SOx(카드 경로와 같은 모양, 모델 호출 없음). 만들 수 없으면 None."""
    plan = getattr(res, "_plan", None)
    if not plan or res.status not in ("ok", "empty"):
        return None
    try:
        from app.tools import catalog as cat_

        prep = cat_.prepare(_card_plan(plan["tool"], {**plan["args"], "pollutant": "sox"}))
        if prep.status != "ok":
            return None
        return {"title": "같은 조건으로 SOx 보기", "reason": "물질을 말하지 않아 NOx로 답했습니다", "plan": {"card": prep.card, "args": prep.card_args, "version": cat_.load().version}, "key": prep.key}
    except Exception:  # noqa: BLE001 꼬리 질문은 덤이다
        return None


def _known_args(known: Any, missing: list[str], card: str = "") -> dict[str, Any]:
    """request_form의 known(질문에서 사용자가 말한 값)을 폼 미리 채우기로. 아는 칸 이름의 단순 값만 받고, 빈 칸으로 물을 칸은 뺀다.
    화면은 이 값을 '고정'으로 보여 주고 빈 칸만 입력받는다."""
    if not isinstance(known, dict):
        return {}
    allowed = set(ARG_SPECS) | _card_slots(card)
    return {k: v for k, v in known.items() if k in allowed and k not in missing and isinstance(v, (str, int, float)) and not isinstance(v, bool) and v != ""}


def _choice_slots(card: str, known: dict[str, Any]) -> list[str]:
    """빈 칸 없이 폼을 열 때 고르게 할 칸: 말하지 않은 필수 선택 칸(기본값이 미리 골라진 채 열린다). 다른 칸에 딸린 칸(visibleWhen)은 뺀다."""
    from app.tools.catalog import load

    c = load().cards.get(card)
    if not c:
        return []
    top = [s for s in c["slots"] if s.get("required") and not s.get("visibleWhen") and s["slot"] not in known]
    if any("default" not in s for s in top):  # 기본값 없는 필수 칸이 있으면 화면이 그 칸을 연다(지금과 같게)
        return []
    return [s["slot"] for s in top]


def _card_slots(card: str) -> set[str]:
    """카드 전용 카드(비교·밤사이 등)의 칸 이름. 모델 도구 칸(ARG_SPECS)에 없는 칸(compare_by·since 등)도 폼에 고정으로 넘길 수 있게 한다."""
    from app.tools.catalog import load

    c = load().cards.get(card)
    return {s["slot"] for s in c["slots"]} if c else set()


def _run_tool(tool: str, args: dict[str, Any], inp: AskInput, ctx: Ctx, tr: Trace, out: dict[str, Any], *, docs: DocSearch | None = None, guardrail: Guardrail | None = None, question: str = "",
              asked: str = "") -> ToolResult | None:
    """도구 하나 실행. 대상 이름이 필요한데 없으면 out["form"]을 채우고 None."""
    args = {k: v for k, v in args.items() if k != "then"}  # 이어 보기는 루프가 따로 실행한다
    if tool == "request_form":
        card = str(args.get("card") or "")
        missing = [str(m) for m in (args.get("missing") or [])]
        if card == "decision_status":  # 도구 이름 → 화면 카드(spec 324): 근거 보기는 '경고 원인', 아니면 'AI 판정 상태'
            card = "alert_cause" if str((args.get("known") or {}).get("view") or "") == "cause" else "decision"
        tr.add("card", "폼 요청", f"{card} · 비어 있는 칸: {', '.join(missing) or '-'}")
        from app.orch.prompts import TOOL_DOMAIN

        is_tool = str(args.get("card") or "") in TOOL_DOMAIN  # 부를 수 있는 도구인데 폼을 열었다 = 대상을 몰랐다
        known = args.get("known") if isinstance(args.get("known"), dict) else {}
        h = TOOLS.get(card)
        if is_tool and h is not None and h.want == "any":
            if card == "rank" and not (known.get("name") or known.get("region")):
                # 순위 폼인데 범위도 대상도 없다 = 굴뚝 하나의 숫자를 물은 것('nox 비율알려줄래', 12-07): 대상 칸이 있는 값 조회 폼으로
                tr.add("code", "폼 바꿈", f"{card} → value(대상을 묻는 폼)")
                card, missing = "value", ["name"]
                args = {**args, "known": {k: v for k, v in known.items() if k in ("pollutant", "period", "date")}}
            else:
                # 범위 도구(초과·빈 칸·상태 묶음·급등 등)는 대상 없이도 된다: 폼 대신 바로 실행(전국, 말한 지역·이름이 있으면 그 범위).
                # 12-07 운영: '문제있는 굴뚝은?'에 화면 카드가 없는 limit_status 폼 → '아래 폼이 없는데?'
                scope = "site_named" if known.get("name") else ("region" if known.get("region") else "national")
                run = {"scope": scope, **{k: v for k, v in known.items() if k in h.args and k != "scope"}}
                tr.add("code", "폼 대신 실행", f"{card}({', '.join(f'{k}={v}' for k, v in run.items())})")
                res = _run_tool(card, run, inp, ctx, tr, out, docs=docs, guardrail=guardrail, question=question)
                if res is not None:  # 기록에는 폼 요청이 아니라 실제로 실행한 도구(다음 턴 이어 받기가 본다)
                    out["plan"] = _to_plan(card, (getattr(res, "_plan", None) or {}).get("args") or run)
                return res
        msg = FORM_SORRY if is_tool else FORM_FILL
        if not missing and not is_tool and "scope" not in known and not args.get("prefill"):  # 앞에서 본 대상을 범위 기본값으로(12-08: 말투 고정 계획 대신 상태로)
            lt = _last_target(inp, ctx.db)
            if lt and "scope" in _card_slots(card):
                args = {**args, "prefill": {"scope": "stack_named" if ":" in lt[0] else "site_named", "name": lt[1]}}
        if not missing and not is_tool:  # 빈 칸 없는 기능 카드 폼(12-07 운영 '리포트 요약해줘'): 화면에 고를 칸이 없어 기본값(전국 일일)으로만 나갔다. 도구 폼은 대상이 빈 칸이라 그대로
            missing = _choice_slots(card, _known_args(args.get("known"), [], card))
            msg = FORM_CHOOSE if missing else msg
        # prefill: 미리 골라 두되 열어 두는 값(직전 대상 범위 등, 코드만 넣는다). known은 사용자가 말한 값이라 잠긴다
        prefill = _known_args(args.get("prefill"), [], card)
        missing += [k for k in prefill if k not in missing]  # 미리 골라 둔 칸도 열어 둔다(범위를 바꾸면 이름도 바꿀 수 있게)
        out["form"] = {"card": card, "args": {**prefill, **_known_args(args.get("known"), missing, card)}, "missing": missing, "message": msg}
        return None
    if tool == "search_law":
        return _search_law(args, tr, docs, guardrail, question, asked=asked, history=law_history(inp) if asked else "")
    if tool == "explain":  # 용어 뜻(12-08): 정해 둔 문장(app/glossary.py). 상태 코드는 DB 상태 코드 표
        from app.glossary import TERMS

        term = str(args.get("term") or "")
        tr.add("code", "용어 설명", f"{term} → 정해 둔 문장(모델 글 아님)")
        if term == "dispute":  # 직전 답이 틀렸다는 말(12-08: 낱말 목록 대신 모델이 고른다). 단정하지 않고 기준을 보이고 어디가 다른지 묻는다
            ai = _last_tool(inp) in ("forecast", "decision_status")
            parts = [basis_text(inp.history) or "직전 답이 없어 무엇이 다른지 확인할 수 없습니다.", *([TERMS["prediction_limits"]] if ai else []), DISPUTE_NOTE]
            return ToolResult("explain", "ok", summary={"text": " ".join(parts), "term": term})
        if term == "status_codes":
            res = run_tool("status_help", {}, ctx)
            res._plan = {"tool": "status_help", "args": {}}
            return res
        text = TERMS.get(term) or CANNOT_TEXT["unclear"]
        if term == "now_lag":  # '최신 값이 언제 거야?'(12-08 측정): 실제 가장 최근 자료 시각을 앞에
            from app.tools.core import latest_as_of

            at = latest_as_of(ctx.db, ctx.now)
            text = (f"지금 가장 최근 자료는 {at:%m-%d %H:%M} 측정분입니다. " if at else "") + text
        return ToolResult("explain", "ok", summary={"text": text, "term": term})
    if tool not in TOOLS:  # 카드 전용 도구도 Agent가 부른다(2026-12-05)
        tr.add("code", "도구 실행", f"모르는 도구 {tool}")
        return ToolResult(tool, "error", notices=["지원하지 않는 도구입니다."])
    plan = _to_plan(tool, args)
    scope = plan["args"].get("scope")
    no_name = scope in ("stack_named", "site_named") and not str(plan["args"].get("name") or "").strip()
    exact = targets.pin(plan["args"], targets.Known.build(ctx.db, _turns(inp), inp.prev_target, inp.shown_targets))  # 모델에게 보인 이름이면 그 id로(해석 없이)
    if exact:
        if out["plan"] is None:  # 기록에는 실제로 실행한 대상(id)을 남긴다: 다음 턴의 [직전 대상]이 이름 해석 없이 이어진다
            out["plan"] = {"card": tool, "args": dict(plan["args"])}
        tr.add("code", "대상", f"직전 대상 그대로: {exact}")
    # 화면 선택은 모델·코드 어느 쪽도 쓰지 않는다(spec 325, 2026-12-04). 이름이 비었으면 폼으로 받는다(서랍에서 연 화면은 폼 대상 칸을 미리 채운다)
    if no_name or scope in ("stack_selected", "site_selected"):
        tr.add("card", "폼 요청", f"{tool} · 대상 이름이 없음")
        prefill = {k: v for k, v in args.items() if k not in ("scope", "name") and v not in (None, "")}
        out["form"] = {"card": tool, "args": prefill, "missing": ["name"], "message": FORM_SORRY}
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
    target = target_of(ctx.db, row["stack_key"]) if row.get("stack_key") else None  # 겹치는 번호도 화면과 같은 id('15-2')
    if not target:
        tr.add("code", "이어 보기", f"{src_tool}의 {pick}번째 행이 굴뚝이 아니어서 건너뜀")
        return None
    args: dict[str, Any] = {"scope": "stack_selected", "target": target}
    allowed = HANDLERS[tool].args
    pol = effective_args(src_tool, {k: v for k, v in src_args.items() if k != "then"}).get("pollutant")
    if (then.get("pollutant") or pol) and "pollutant" in allowed:
        args["pollutant"] = then.get("pollutant") or pol  # 이어서 볼 물질을 따로 말했으면 그것(spec 325 시나리오에서 발견)
    for k in ("period", "measure", "view"):  # view: decision_status의 판정 근거(spec 324). 받지 않는 도구에는 넘기지 않는다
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


LAW_LIMIT_S = 15.0  # 법령 검색·요약 한 번을 기다리는 시간


def _in_time(fn: Any, limit_s: float) -> Any:
    """limit_s 안에 끝나지 않으면 TimeoutError. 남은 일은 뒤에서 끝나고 결과는 버린다."""
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(fn).result(timeout=limit_s)
    finally:
        pool.shutdown(wait=False)


def law_history(inp: AskInput, turns: int = 2) -> str:
    """법령 요약 모델에 줄 직전 대화(질문과 답 앞부분). '그건 어떤거야?'가 무엇을 가리키는지 요약 모델도 알게 한다(12-11 실측 #28)."""
    return "\n".join(f"- 사용자: {str(h.get('q') or '')[:200]} → 답: {' '.join(str(h.get('result') or '').split())[:300]}" for h in inp.history[-turns:] if h.get("q"))


def _search_law(args: dict[str, Any], tr: Trace, docs: DocSearch | None, guardrail: Guardrail | None, question: str, asked: str = "", history: str = "") -> ToolResult:
    """법령·문서 검색. 지식 기반(현행만)에서 찾아 근거 조각만으로 요약하고, 숫자·인용을 코드가 확인한다. 꺼져 있으면 요청만 기록한다."""
    q, pol = str(args.get("query") or ""), args.get("pollutant")
    picked = [str(d) for d in (args.get("docs") or []) if isinstance(d, str)][:3]  # 법령 Agent가 고른 문서(12-06, 힌트)
    sits = [str(x) for x in (args.get("situation") or []) if isinstance(x, str)][:2]  # 상황 지도(12-08, app/law_situations)
    tr.add("card", "법령 검색 요청", f"검색어 '{q}'" + (f" · 물질 {pol}" if pol else "") + (f" · 문서 {', '.join(picked)}" if picked else "") + (f" · 상황 {', '.join(sits)}" if sits else "")
           + (f" · 제재 {', '.join(args.get('sanction') or [])}" if args.get("sanction") else ""))
    if docs is None:
        tr.add("card", "문서 검색", "건너뜀(지식 기반에 연결되지 않음 — 서버에서 자동으로 켜짐)")
        return ToolResult("search_law", "unsupported", title="법령 검색", notices=[f"법령 검색은 이 환경에서 아직 연결되지 않았습니다. 요청은 기록했습니다: '{q}'"])
    try:
        sanc = [str(x) for x in (args.get("sanction") or []) if isinstance(x, str)][:2]  # 물은 제재(지도 방식 act_sanction에서만)
        more = {k: v for k, v in (("docs", picked), ("situations", sits), ("sanctions", sanc)) if v}  # 고른 것이 있을 때만 넘긴다(카드 경로는 검색어·물질만)
        if args.get("ratio_pct") is not None:
            from app.docs_search import over_rate

            fact = over_rate(float(args["ratio_pct"]))
            question, asked = f"{question} {fact}", (f"{asked} {fact}" if asked else "")
        if asked:  # 반복형 에이전트: 요약은 사용자가 한 말에 답한다(검색은 검색어로)
            more.update(asked=asked, history=history)
        ans = _in_time(lambda: docs.search(q, pol, question, **more), LAW_LIMIT_S)
    except Exception as e:  # noqa: BLE001 권한·시간 초과·지식 기반 오류
        tr.add("db", "문서 검색", f"실패({type(e).__name__})")
        return ToolResult("search_law", "error", title="법령 검색", summary={"retrieved": True, "status": "error"}, notices=["법령 검색에 실패했습니다. 잠시 뒤 다시 시도해 주십시오."])
    tr.add("db", "문서 검색", f"지식 기반(Titan V2 임베딩 · OpenSearch HYBRID) · 현행만 · {ans.n_hits}조각 · {ans.ms}ms")
    return _law_result(ans, q, tr, guardrail, question, retrieved=True, title=f"법령 검색: {q}")


def _law_result(ans: Any, q: str, tr: Trace, guardrail: Guardrail | None, question: str, *, retrieved: bool, title: str, extra_notes: list[str] | tuple = ()) -> ToolResult:
    """요약 답 → 결과: 경과 기록, 출력 가드레일(찾은 조각을 근거로), 표. 문서 검색과 미리 찾은 원문 조각(조건형 법령 카드)이 함께 쓴다."""
    if ans.model:
        tr.add("bedrock", "문서 요약", f"{ans.model.rsplit('.', 1)[-1]} · 입력 {ans.tokens_in}토큰(캐시 {getattr(ans, 'tokens_cache', 0)}) · 출력 {ans.tokens_out}토큰")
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
                                                                                                             "tokens_cache_read": getattr(ans, "tokens_cache", 0), "tokens_cache_write": getattr(ans, "tokens_write", 0),
                                                                                                             "retrieved": retrieved, "guarded": guarded}, notices=[*ans.notes, *extra_notes])  # retrieved·guarded: 질의 기록용(bedrock_usage)


__all__ = ["AskInput", "ask"]
