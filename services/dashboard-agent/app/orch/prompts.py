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
    "rank": "값 높은·낮은 순위(metric=ratio면 기준 대비 % 순)",
    "reception": "안 들어온 굴뚝 목록(view=missing)·굴뚝별 수신률(rate, 낮은 순). 끊김·공백·가동중지 많은 곳도 이것. 전국·지역·사업장 모두",
    "value": "굴뚝 하나 숫자(measure)",
    "trend": "굴뚝 하나 추이",
    "margin": "기준까지 여유",
    "last_ok": "마지막 정상 수신 시각(view=first면 자료가 언제부터 있나)",
    "hour_pattern": "시각(0~23시)별 평균('주로 몇 시에 높아')",
    "stack_summary": "굴뚝 한 장 요약(막연할 때)",
    "gaps": "굴뚝 하나의 값이 비는 이유",
    "site_view": "사업장 굴뚝들 상태·비교",
    "site_info": "사업장 정보",
    "find": "이름 찾기(query). 이름을 말했으면 쓰지 않는다",
    "status_help": "상태 코드 뜻 표",
    # 카드 전용이던 기능(2026-12-05: 모델이 폼만 열 수 있어 화면 선택으로 엉뚱하게 채워졌다)
    "signal": "범위 굴뚝을 상태별로 센다. group_by=sigungu 시군구별·site 사업장별 묶음(모든 굴뚝·몇 개·현황). '기준 N% 넘은 곳'은 attention",
    "excluded": "상태 코드·값 없음 칸 수(status 하나만, group_by stack·site·sigungu·reason). 가동중지·점검 많은 곳",
    "exceed_history": "기간 안 초과 횟수·이어진 구간",
    "exceed_duration": "굴뚝 하나 초과가 이어진 시간",
    "month_card": "월 성적표(초과·최고·수신률, 지난달 대비)",
    "overnight": "밤사이 새로 초과·해제·미수신(since)",
    "compare": "비교: 굴뚝 하나 두 기간(period_a·period_b) 또는 두 굴뚝(compare_by=target, name_b)",
    "region_compare": "같은 지역 안 이 사업장 위치",
    "device_suspect": "굴뚝 하나 측정기 이상 단서",
    "complaint": "사업장 그날 민원 대응 한 장",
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
PER = [*PERIOD_IDS, "week"]
COMMON = {
    "scope": _st(SCOPES),
    "name": _st(d="사용자가 쓴 이름 그대로 + 굴뚝 번호. 겹치는 번호는 '1-2'"),
    "region": _st(),
    "period": _st(PER, "latest=지금, week=지난 7일(일주일·4~7일), month=이번 달, last_month=지난달"),
    "date": _st(d="YYYY-MM-DD, [날짜표]에서"),
    "date_from": _st(d="날짜 범위를 말했을 때만"), "date_to": _st(), "time_from": _st(d="HH:MM, 시각을 말했을 때만"), "time_to": _st(),
    "pollutant": _st(POLLUTANTS),
    "then": {"type": "object", "properties": {"tool": _st(CHAIN_TO), "pick": {"type": "integer"}, "period": _st(PER),
                                              "measure": _st(["last", "mean", "max", "min"]), "pollutant": _st(POLLUTANTS)}},
}
DATA_ONLY = {"measure": _st(["last", "mean", "max", "min", "median", "stddev", "ratio", "peak_time"]), "condition": _st(["exceed", "near"]), "threshold": {"type": "number"},
             "direction": _st(["high", "low"]), "metric": _st(["value", "ratio"]), "top_n": {"type": "integer"}, "view": _st(["missing", "rate", "first"]), "query": _st(),
             "group_by": _st(["status", "sido", "sigungu", "site", "stack", "reason"]),
             "status": _st(["stopped", "checking", "no_signal", "maintenance", "inspection", "not_monitored", "null_value"], "stopped 가동중지, inspection 점검, maintenance 보수, checking 확인중, null_value 값 없음"),
             "compare_by": _st(["period", "target"]), "name_b": _st(), "period_a": _st(PER), "period_b": _st(PER), "since": _st(["evening", "midnight", "h6"])}
DEC_ONLY = {"view": _st(["status", "cause"]), "top_n": {"type": "integer"}}

FORM = _tool("request_form", "대상 굴뚝을 모를 때 폼으로 묻는다. 도구에 없는 기능은 그 카드 폼을 연다", {"card": _st(FORM_CARDS), "known": {"type": "object"}}, ["card"])
PASS = _tool("pass", "내 분야가 아닐 때", {})
WHY = ("out_of_scope", "unsupported", "unclear", "abuse")
CANNOT = _tool("cannot", "도구로 답할 수 없을 때(답 문장은 시스템이 쓴다)", {"why": _st(WHY), "card": _st(d="가장 가까운 request_form card")}, ["why"])
LAW = _tool("search_law", "법령 문서 검색", {"query": _st(), "pollutant": _st(POLLUTANTS)}, ["query"])
ROUTE = _tool("route", "분야", {"d": {"type": "array", "items": _st(["data", "decision", "law", "other", "out"])}}, ["d"])


def _dispatcher(tools: dict[str, str], extra: dict) -> dict:
    return _tool("q", "; ".join(f"{k}={v}" for k, v in tools.items()), {"tool": _st(list(tools)), **COMMON, **extra}, ["tool"])


R_COMMON = """도구만 고른다. 글은 쓰지 않는다(사용자에게 보이지 않는다). 답 문장은 시스템이 쓴다.
- 맞는 도구가 없으면 비슷한 도구로 바꾸지 말고 cannot(why: 범위 밖 out_of_scope · 없는 기능 unsupported · 뜻 모름 unclear · 욕설 abuse).
- 값은 도구로만. 말 안 한 이름·날짜·지역은 비운다(기본값 있음).
- 대상: 질문 속 이름·범위 > [직전 대상] > 없으면 request_form.
- '2위·세 번째'는 [보여 준 대상] 순번, '처음 본'은 [본 대상 순서] 순번의 이름을 name에.
- 날짜는 [날짜표]에서 고른다. '지금'은 period=latest.
- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass."""
R_DATA = """- 범위 말 없는 목록은 전국. 막연하면 stack_summary. 기간 말 있으면 value+mean.
- 묻는 것이 둘이면 함께 부른다('초과한 곳 + 빈 값' → attention + reception).
- 'N위·첫 번째 굴뚝의 X'는 목록 도구 + then{tool: X, pick: N, period·measure: 그 말대로}.
- 이름을 말했으면 find 없이 그 도구 name에. 사업장 굴뚝들(비교·전부)은 site_view. 이름은 사용자가 쓴 말 그대로(완성하지 않는다).
- 끊김·공백·미수신 많은 곳은 reception(rate). 가동중지·점검·보수·값 없음은 excluded(status). 최댓값 순위로 대신하지 않는다. '비율'은 rank metric=ratio.
- 목록·'모든 굴뚝'·몇 개·현황은 나열하지 말고 signal로 묶는다(전국이면 group_by=sido, 지역이면 sigungu, '사업장별'이면 site). '모든 ○○'처럼 이름이 여러 곳이면 scope=sites_named.
- 합계는 지원하지 않는다(농도 합은 의미 없음). 내일·다음 주처럼 먼 앞날의 값·예측은 cannot(unsupported)(AI 판정은 60분 안만). 'N일~M일'·'오전만·N시부터'처럼 세세한 범위만 date_from·date_to·time_from·time_to, 아니면 period."""
R_DEC = """- 주의·경고·위험·판단 보류는 AI 단계. 여러 곳 목록('곧 넘을 곳')은 forecast, 굴뚝·사업장 하나는 예측(60분 뒤 비율·진입 확률)도 decision_status.
- '왜'는 view=cause."""
R_LAW = "질문 중 기준·의무·절차·기한·처분·조치·용어 뜻 부분만(나머지는 다른 Agent) 법령·고시 용어 구로 search_law에. 그런 부분이 있으면 글로 설명하지 말고 꼭 부른다. 말 안 한 조항·수치는 넣지 않는다. 내 분야가 하나도 없으면 pass."
R_SUP = ("질문의 분야를 고른다(여럿 가능): data 측정값·수신·순위·사업장·굴뚝 목록, decision AI 판정·단계·예측, "
         "law 기준·의무·절차·처분·조치·용어, other 확실하지 않음(서비스 사용법·맥락이 있어야 아는 말 포함), "
         "out 굴뚝·대기·환경 법령·이 서비스와 분명히 무관함(잡담·다른 주제·뜻 없는 글자). 조금이라도 관련 있으면 out이 아니다. [직전]은 앞 대화다.")


def _general_rules() -> str:
    waiting = "·".join(waiting_titles(_load_catalog()))
    common = R_COMMON.replace("\n- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass.", "")
    return (common + "\n" + R_DATA + "\n" + R_DEC + "\n- " + R_LAW.replace(" 내 분야가 하나도 없으면 pass.", "")
            + f"\n- 준비 중 기능({waiting})은 cannot(unsupported).")


AGENTS: dict[str, tuple[str, list[dict]]] = {
    "data": (R_COMMON + "\n" + R_DATA, [_dispatcher(DATA_TOOLS, DATA_ONLY), FORM, CANNOT, PASS]),
    "decision": (R_COMMON + "\n" + R_DEC, [_dispatcher(DECISION_TOOLS, DEC_ONLY), FORM, CANNOT, PASS]),
    "law": (R_LAW, [LAW, PASS]),
    "general": (_general_rules(), [_dispatcher({**DATA_TOOLS, **DECISION_TOOLS}, {**DATA_ONLY, "view": _st(["missing", "rate", "status", "cause"])}), LAW, FORM, CANNOT]),
}
TOOL_DOMAIN = {**{k: "data" for k in DATA_TOOLS}, **{k: "decision" for k in DECISION_TOOLS}, "search_law": "law"}


def size_report() -> dict[str, int]:
    """호출마다 모델이 받는 규칙 + 도구 정의 글자 수(시험이 10% 안팎인지 본다)."""
    import json

    out = {k: len(r) + len(json.dumps(t, ensure_ascii=False)) for k, (r, t) in AGENTS.items()}
    out["supervisor"] = len(R_SUP) + len(json.dumps([ROUTE], ensure_ascii=False))
    return out
