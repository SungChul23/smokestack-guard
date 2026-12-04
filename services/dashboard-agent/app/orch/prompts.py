"""분야별 규칙과 축약 도구 정의(spec 326 contracts/agent-prompts.md).

- 도구는 분야마다 디스패처 `q` 하나다. 어느 도구인지는 `q.tool` 허용 값으로 고르고, 공통 칸은 한 번만 정의한다.
- 허용 값 목록은 llm_schema·카탈로그에서 가져온다(손으로 다시 쓰지 않는다).
- 12-04 실측 보강(research 11 R2): 이어 보기의 기간·집계, latest=지금, 굴뚝들 비교=site_view, 섞인 질문은 함께.
"""

from __future__ import annotations

from typing import Any

from app.tools.catalog import load as _load_catalog
from app.tools.catalog import waiting_titles
from app.tools.core import PERIOD_IDS
from app.tools.llm_schema import CHAIN_TO, POLLUTANTS, SCOPES, build_tools

DOMAINS = ("data", "decision", "law", "video")
DATA_TOOLS = {
    "attention": "기준 초과(exceed)·근접(near) 굴뚝 목록",
    "rank": "높은·낮은 순위",
    "reception": "안 들어온 굴뚝 목록(view=missing)·굴뚝별 수신률(rate). 전국·지역·사업장 모두 된다",
    "value": "굴뚝 하나 숫자(measure)",
    "trend": "굴뚝 하나 추이",
    "margin": "기준까지 여유",
    "last_ok": "마지막 정상 수신 시각",
    "stack_summary": "굴뚝 한 장 요약(막연할 때)",
    "gaps": "굴뚝 하나의 값이 비는 이유",
    "site_view": "사업장 굴뚝들 상태·비교",
    "site_info": "사업장 정보",
    "find": "이름 찾기(query). 이름을 말했으면 쓰지 않는다",
    "status_help": "상태 코드 뜻 표",
}
DECISION_TOOLS = {"decision_status": "굴뚝·사업장 AI 판정(view=status|cause)", "forecast": "곧 넘을 곳 목록"}
INTERMEDIATE = ("find",)  # 결과를 보고 한 번 더 고르는 도구(research 11 R1)


def _st(enum: Any = None, d: str | None = None) -> dict:
    o: dict[str, Any] = {"type": "string"}
    if enum:
        o["enum"] = list(enum)
    if d:
        o["description"] = d
    return o


def _tool(name: str, desc: str, props: dict, req: list[str] | None = None) -> dict:
    j: dict[str, Any] = {"type": "object", "properties": props}
    if req:
        j["required"] = req
    return {"toolSpec": {"name": name, "description": desc, "inputSchema": {"json": j}}}


SPECS = {t["toolSpec"]["name"]: t["toolSpec"]["inputSchema"]["json"] for t in build_tools()}
FORM_CARDS = SPECS["request_form"]["properties"]["card"]["enum"]
PER = list(PERIOD_IDS)
COMMON = {
    "scope": _st(SCOPES),
    "name": _st(d="사업장 굴뚝 번호. 겹치는 번호는 '1-2'"),
    "region": _st(),
    "period": _st(PER, "latest=지금, month=이번 달, last_month=지난달"),
    "date": _st(d="YYYY-MM-DD, [날짜표]에서"),
    "pollutant": _st(POLLUTANTS),
    "then": {"type": "object", "properties": {"tool": _st(CHAIN_TO), "pick": {"type": "integer"}, "period": _st(PER),
                                              "measure": _st(["last", "mean", "max", "min"]), "pollutant": _st(POLLUTANTS)}},
}
DATA_ONLY = {"measure": _st(["last", "mean", "max", "min", "ratio", "peak_time"]), "condition": _st(["exceed", "near"]), "threshold": {"type": "number"},
             "direction": _st(["high", "low"]), "top_n": {"type": "integer"}, "view": _st(["missing", "rate"]), "query": _st()}
DEC_ONLY = {"view": _st(["status", "cause"]), "top_n": {"type": "integer"}}

FORM = _tool("request_form", "대상 굴뚝을 모를 때 폼으로 묻는다. 도구에 없는 기능은 그 카드 폼을 연다", {"card": _st(FORM_CARDS), "known": {"type": "object"}}, ["card"])
PASS = _tool("pass", "내 분야가 아닐 때", {})
LAW = _tool("search_law", "법령 문서 검색", {"query": _st(), "pollutant": _st(POLLUTANTS)}, ["query"])
ROUTE = _tool("route", "분야", {"d": {"type": "array", "items": _st(["data", "decision", "law", "video", "other"])}}, ["d"])


def _dispatcher(tools: dict[str, str], extra: dict) -> dict:
    return _tool("q", "; ".join(f"{k}={v}" for k, v in tools.items()), {"tool": _st(list(tools)), **COMMON, **extra}, ["tool"])


R_COMMON = """도구만 고른다. 답 문장은 시스템이 쓴다. 글로 되묻지 않는다.
- 값은 도구로만. 말 안 한 이름·날짜·지역은 비운다(기본값 있음).
- 대상: 질문 속 이름·범위 > [직전 대상] > 없으면 request_form.
- '2위·세 번째'는 [보여 준 대상] 순번, '처음 본'은 [본 대상 순서] 순번의 이름을 name에.
- 날짜는 [날짜표]에서 고른다. '지금'은 period=latest.
- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass."""
R_DATA = """- 범위 말 없는 목록은 전국. 막연하면 stack_summary. 기간 말 있으면 value+mean.
- 묻는 것이 둘이면 함께 부른다('초과한 곳 + 빈 값' → attention + reception).
- 'N위·첫 번째 굴뚝의 X'는 목록 도구 + then{tool: X, pick: N, period·measure: 그 말대로}.
- 이름을 말했으면 find 없이 그 도구 name에. 사업장 굴뚝들(비교·전부)은 site_view."""
R_DEC = """- 주의·경고·위험·판단 보류는 AI 단계. 목록·예측은 forecast, 굴뚝 하나는 decision_status.
- '왜'는 view=cause."""
R_LAW = "질문 중 기준·의무·절차·기한·처분·조치·용어 뜻 부분만(나머지는 다른 Agent) 법령·고시 용어 구로 search_law에. 그런 부분이 있으면 글로 설명하지 말고 꼭 부른다. 말 안 한 조항·수치는 넣지 않는다. 내 분야가 하나도 없으면 pass."
R_SUP = "질문의 분야를 고른다(여럿 가능): data 측정값·수신·순위·사업장, decision AI 판정·단계·예측, law 기준·의무·절차·처분·용어, video 영상, other 모름."


def _general_rules() -> str:
    waiting = "·".join(waiting_titles(_load_catalog()))
    common = R_COMMON.replace("\n- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass.", "")
    return (common + "\n" + R_DATA + "\n" + R_DEC + "\n- " + R_LAW.replace(" 내 분야가 하나도 없으면 pass.", "")
            + f"\n- 범위 밖(주식·날씨)·욕설만이면 도구 없이 한 줄 안내. 준비 중 기능({waiting})은 '아직 준비 중'이라고 답한다.")


AGENTS: dict[str, tuple[str, list[dict]]] = {
    "data": (R_COMMON + "\n" + R_DATA, [_dispatcher(DATA_TOOLS, DATA_ONLY), FORM, PASS]),
    "decision": (R_COMMON + "\n" + R_DEC, [_dispatcher(DECISION_TOOLS, DEC_ONLY), FORM, PASS]),
    "law": (R_LAW, [LAW, PASS]),
    "general": (_general_rules(), [_dispatcher({**DATA_TOOLS, **DECISION_TOOLS}, {**DATA_ONLY, "view": _st(["missing", "rate", "status", "cause"])}), LAW, FORM]),
}
TOOL_DOMAIN = {**{k: "data" for k in DATA_TOOLS}, **{k: "decision" for k in DECISION_TOOLS}, "search_law": "law"}


def size_report() -> dict[str, int]:
    """호출마다 모델이 받는 규칙 + 도구 정의 글자 수(시험이 10% 안팎인지 본다)."""
    import json

    out = {k: len(r) + len(json.dumps(t, ensure_ascii=False)) for k, (r, t) in AGENTS.items()}
    out["supervisor"] = len(R_SUP) + len(json.dumps([ROUTE], ensure_ascii=False))
    return out
