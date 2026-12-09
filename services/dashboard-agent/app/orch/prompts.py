"""분야별 규칙과 축약 도구 정의(spec 326 contracts/agent-prompts.md).

- 도구는 분야마다 디스패처 `q` 하나다. 어느 도구인지는 `q.tool` 허용 값으로 고르고, 공통 칸은 한 번만 정의한다.
- 허용 값 목록은 llm_schema·카탈로그에서 가져온다(손으로 다시 쓰지 않는다).
- 12-04 실측 보강(research 11 R2): 이어 보기의 기간·집계, latest=지금, 굴뚝들 비교=site_view, 섞인 질문은 함께.
"""

from __future__ import annotations

from typing import Any

from app import law_docs, law_situations
from app.glossary import TERM_HINTS
from app.tools import semantic
from app.tools.catalog import load as _load_catalog
from app.tools.catalog import waiting_titles
from app.tools.core import PERIOD_IDS, WEEK_PERIODS
from app.tools.llm_schema import CHAIN_TO, POLLUTANTS, SCOPES, build_tools

DOMAINS = ("data", "decision", "law", "video")
DATA_TOOLS = {
    "limit_status": "기준 대비 현황(측정값): 넘은·가까운 곳(지금 look=now·기간 중 any), 초과 횟수·초과가 가장 많은 굴뚝(count), 오래 이어진 초과(duration), 새로 넘음(new+since). 근접은 condition=near. '지금 주의·경고·위험 단계(인/이상) 몇 곳'은 grade(+or_above), 'N% 이상 몇 곳'은 threshold=N+at_least",
    "rank": "기준 대비 %(기본)·측정값(ppm, metric=value)이 높은·낮은 순위만. 빈 칸·가동중지·초과 횟수가 많은 순은 그 도구",
    "empty_cells": "빈 칸 현황: 끊김·공백·미수신·안 들어옴·가동중지·점검·보수·값 없음·왜 비었나·언제부터·마지막 정상. 이것들이 가장 많은 굴뚝·많은 순도 이 도구(이유를 말했으면 focus)",
    "value": "굴뚝 하나 숫자(measure)",
    "trend": "굴뚝 하나 추이(사업장이면 굴뚝별)",
    "margin": "기준까지 여유",
    "why_now": "굴뚝 하나가 지금 왜 초과·근접·정상인지 측정값 근거(가장 최근 값·기준·넘은 시작·그 앞 빈 구간). AI 판정 단계의 이유는 decision_status view=cause",
    "first_seen": "자료가 언제부터 있나(처음 들어온 때)",
    "hour_pattern": "시각(0~23시)별 평균('주로 몇 시에')",
    "surge": "급등·갑자기 오른 굴뚝(최근 hours시간, 기본 3·최대 24)",
    "stack_summary": "굴뚝 한 장 요약(막연할 때)",
    "site_view": "사업장 굴뚝들 상태·비교",
    "site_info": "사업장 정보",
    "find": "이름 찾기(query)",
    # 카드 전용이던 기능(2026-12-05). 월 성적표·민원·지역 안 위치·상태 코드 뜻은 12-06에 모델 목록에서 뺐다(운영 질문에 없음, 물으면 미지원 + 카드)
    "signal": "범위 굴뚝을 상태별로 센다(묶기는 group_by). '기준 N% 넘은 곳 목록'은 limit_status",  # 묶는 규칙은 R_DATA에(같은 말을 두 번 싣지 않는다)
    "compare": "비교: 굴뚝 하나 두 기간(period_a·period_b) 또는 두 굴뚝(compare_by=target, name_b)",
    "device_suspect": "굴뚝 하나 측정기 이상 단서",
    "screen": "대시보드 화면 묶음 그대로(show): 우선 확인 5곳 top5, 경고 목록·경고 배지 숫자 alerts, 상승 추세 알림 rising",
}
# 판정 도구 둘을 하나로 합친 것은 12-06 고정 31문항에서 '밤사이 새로 넘은 곳'이 곧 넘을 곳으로 새어 되돌렸다
DECISION_TOOLS = {"decision_status": "굴뚝·사업장 하나의 AI 판정(view: status 지금·cause 왜·history 지난 흐름·check 예측 대 그 뒤 실측)", "forecast": "곧 넘을 곳 목록"}
JUDGE_ALIASES = ("ai_judgment",)  # 받기만 한다(기록)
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
PER = [*PERIOD_IDS, *WEEK_PERIODS]
COMMON = {
    "scope": _st(SCOPES), "name": _st(), "region": _st(), "period": _st(PER), "date": _st(), "date_from": _st(), "date_to": _st(),
    "time_from": _st(), "time_to": _st(), "days": {"type": "integer"}, "pollutant": _st(POLLUTANTS),
    "then": {"type": "object", "properties": {"tool": _st(CHAIN_TO), "pick": {"type": "integer"}, "period": _st(PER),
                                              "measure": _st(["last", "mean", "max", "min", "median", "stddev"]), "pollutant": _st(POLLUTANTS)}},
}
DATA_ONLY = {"measure": _st(["last", "mean", "max", "min", "median", "stddev", "ratio", "peak_time"]), "condition": _st(["exceed", "near"]), "threshold": {"type": "number"},
             "hours": {"type": "integer"}, "min_stacks": {"type": "integer"}, "direction": _st(["high", "low"]), "metric": _st(["value", "ratio"]),
             "top_n": {"type": "integer"}, "query": _st(), "look": _st(["now", "any", "count", "duration", "new"]), "grade": _st(["주의", "경고", "위험", "초과"]),
             "or_above": {"type": "boolean"}, "at_least": {"type": "boolean"},
             "focus": _st(["empty", "stopped", "no_signal", "maintenance", "inspection", "checking", "not_monitored", "null_value", "no_row", "breaks"]),
             "group_by": _st(["status", "sido", "sigungu", "site", "stack", "reason"]),
             "filter": {"type": "object", "properties": {"ratio_min": {"type": "number"}, "ratio_max": {"type": "number"}, "rate_min": {"type": "number"},
                                                         "rate_max": {"type": "number"}, "region": _st(), "region_not": _st(), "no_data": _st(["exclude", "only"])}},
             "show": _st(["top5", "alerts", "rising"]), "compare_by": _st(["period", "target"]), "name_b": _st(), "period_a": _st(PER), "period_b": _st(PER),
             "since": _st(["evening", "midnight", "h6"])}
DEC_ONLY = {"view": _st(["status", "cause", "history", "check"]), "top_n": {"type": "integer"}}
STEPF = {"from_step": {"type": "integer"}}  # 앞 호출 결과 전체를 대상으로(12-09, app/parts.py)

# 도구 설명(12-09 결정): 무엇을 하는지 + 주의(도구가 보장하는 동작)만. 칸의 형·허용 값은 스키마에 맡긴다.
# 측정 자료는 data 하나(칸 → 내부 조회는 app/tools/semantic.py·compose.py 한 곳)
DATA = _tool("data", """측정 자료를 범위·기간별로 조회한다. 지표(metric: 기준 대비 %·ppm·단계·초과·빈 칸·변화·굴뚝 수)를 집계(agg)하고 묶어서(by) 본다. 비우면 지금 상태.
주의:
- 값이 없는 칸은 0이 아니라 없다고 반환하고, 뺀 칸 수를 함께 반환한다.
- 굴뚝끼리는 기준 대비 %로 비교한다. 물질은 더하지 않는다(both는 나란히).
- from_step이면 앞 호출 결과의 사업장·굴뚝 전체가 대상이다.""", {
    **COMMON, "pollutant": _st([*POLLUTANTS, "both"]),
    "metric": _st(semantic.METRICS), "agg": _st(semantic.AGGS), "by": _st(semantic.BY), "grade": _st(semantic.GRADES), "or_above": {"type": "boolean"},
    "at_least": {"type": "number"}, "near": {"type": "boolean"}, "since": _st(["evening", "midnight", "h6"]), "empty_reason": _st(semantic.EMPTY_REASONS),
    "hours": {"type": "integer"}, "sort": _st(["high", "low"]), "top_n": {"type": "integer"},
    "vs": {"type": "object", "properties": {"period_b": _st([*PER, "yesterday_same_time"]), "name_b": _st(), "same_region": {"type": "boolean"}}},
    "limit_scale": {"type": "number"}, "preset": _st(semantic.PRESETS), "filter": DATA_ONLY["filter"], **STEPF,
})
WHY_TOOL = _tool("why", """굴뚝 하나가 지금 왜 그 상태(초과·근접·정상)인지 측정값 근거를 조회한다. about=device면 측정기 이상 단서.
주의:
- 원인(설비·가동)은 추정하지 않는다. AI 판정의 이유는 판정 도구가 맡는다.""", {"name": _st(), "pollutant": _st(POLLUTANTS), "about": _st(["now", "device"])}, ["name"])
INFO = _tool("info", """사업장·굴뚝의 기준 정보(지역·주소·굴뚝 수·허용기준), 자료가 언제부터 있는지, 이름 찾기를 조회한다.""",
             {"name": _st(), "about": _st(["info", "first_data"]), "query": _st()})
REPORT = _tool("report", """운영 요약 리포트(표·CSV·PDF)를 만든다.
주의:
- 물질이 3종 이상이면 표에는 2종(pollutants), 나머지는 요약과 CSV에 들어간다.""",
               {"scope": _st(SCOPES), "name": _st(), "region": _st(), "date": _st(), "date_from": _st(), "date_to": _st(),
                "kind": _st(["daily", "today", "weekly", "monthly", "last_month", "date", "range"]), "pollutants": {"type": "array", "items": _st()}, **STEPF})
FORM = _tool("request_form", "대상 등 꼭 필요한 값을 모를 때 그 카드의 폼으로 묻는다.", {"card": _st(FORM_CARDS), "known": {"type": "object"}}, ["card"])
PASS = _tool("pass", "내 분야가 아닐 때 맞는 분야로 넘긴다.", {"to": _st(["data", "decision", "law", "none"])})
AGAIN = _tool("again", "직전 호출을 바뀐 칸만 넣어 다시 한다(나머지 칸은 이어 받는다).", {"set": {"type": "object"}}, ["set"])
WHY = ("out_of_scope", "unsupported", "unclear", "abuse", "sum", "future", "screen", "emission")
BASIS = _tool("last_basis", "직전 답이 어떤 기준(물질·기간·자료 시각)이었는지를 기록으로 답한다.", {})
CANNOT = _tool("cannot", "도구로 답할 수 없을 때. 답 문장은 시스템이 이유(why)로 쓴다.", {"why": _st(WHY), "card": _st()}, ["why"])
LAW = _tool("search_law", """법령 문서를 검색해 근거로 요약한다.
주의:
- 찾은 문서에 없는 조항·수치는 쓰지 않는다.""", {"query": _st(), "pollutant": _st(POLLUTANTS),
                                          "situation": {"type": "array", "items": _st(list(law_situations.SITUATIONS))},
                                          "docs": {"type": "array", "items": {"type": "string"}}}, ["query"])
EXPLAIN = _tool("explain", "이 서비스 용어·기준의 뜻을 정해 둔 문장으로 답한다(자료 조회 아님).",
                {"term": _st(list(TERM_HINTS))}, ["term"])  # 12-08, app/glossary.py
# 법령 Agent의 explain: 법과 맞닿은 서비스 말 두 개만(12-08 측정: 법령 질문에 용어 설명을 고름)
EXPLAIN_LAW = _tool("explain", "이 서비스가 정한 말의 뜻(초과와 법적 위반이 같은 말인지·TMS란)만 답한다. 법·규정이 정한 것은 search_law.",
                    {"term": _st(["exceed_vs_violation", "tms"])}, ["term"])
ROUTE = _tool("route", "분야", {"d": {"type": "array", "items": _st(["data", "decision", "law", "other", "out"])}}, ["d"])


def _dispatcher(tools: dict[str, str], extra: dict) -> dict:
    return _tool("q", "; ".join(f"{k}={v}" for k, v in tools.items()), {"tool": _st(list(tools)), **COMMON, **extra}, ["tool"])


R_COMMON = """도구만 고른다(글은 사용자에게 보이지 않는다).
- 값은 도구로만. 말하지 않은 이름·날짜는 비운다.
- 대상: 질문 속 이름 > [직전 대상] > 없으면 request_form. '2위·처음 본'은 [보여 준 대상]·[본 대상 순서]에서. 날짜는 [날짜표]에서.
- 맞는 도구가 없으면 cannot, 내 분야가 하나도 없으면 pass."""
R_DATA = """- 범위 말이 없으면 전국. [직전 대상]은 '그·이·여기'처럼 가리킬 때만.
- 직전 답의 조건만 바꾸는 말('SOx로'·'어제로'·'그중 80% 넘는 것만')은 again."""
R_DEC = """- 여러 곳 목록은 forecast, 굴뚝·사업장 하나는 decision_status. 지금 측정값 단계·N% 이상 개수는 pass to=data."""
R_LAW = "법·규정이 정해 둔 것(처분·의무·기준·절차·조문)을 물으면 search_law. 이 서비스 말의 뜻만 explain. 법을 묻지 않으면 pass."
# 법령 Agent만: 지식 기반 문서 목록에서 답할 문서를 고른다(12-06 검색 시험: 사용자 말과 법령 말이 달라 엉뚱한 문서가 오던 것. 문서 제목에 법령 말이 있다)
_LAW_DOCS = """
- situation은 상황을 물을 때 0~2개, query는 법령 용어로, docs는 아래 [문서 목록]의 id 1~3개.
[문서 목록]
""" + law_docs.catalog_text()
R_SUP = ("질문의 분야를 답이 어디서 나오는지로 고른다(여럿 가능). "
         "data: 측정 자료에서 나오는 답(값·기준 대비 %·지금 단계·초과한 곳·순위·추이·수신·사업장·굴뚝 정보). "
         "decision: AI 판정·예측에서 나오는 답(곧 넘을지·AI 사전 예측·AI가 왜 그렇게 봤나·예측이 맞았나). "
         "law: 법·규정이 정해 둔 것에서 나오는 답(그러면 어떻게 되나·무엇을 해야 하나·처분·과태료·의무·대상인가·기준이 법에 얼마인가·규정이 있나·조문 원문). "
         "'초과'가 들어 있어도 일어난 사실을 물으면 data, 그 결과·해야 할 일을 물으면 law. "
         "other: 이 서비스 말·화면 사용법이거나 확실하지 않음. out: 굴뚝·대기·환경 법령·이 서비스와 분명히 무관함(잡담·다른 주제·뜻 없는 글자). "
         "[직전]은 앞 대화다. 이어 묻는 말이면 직전 분야를 따른다.")


def _general_rules() -> str:
    waiting = "·".join(waiting_titles(_load_catalog()))
    common = R_COMMON.replace(", 내 분야가 하나도 없으면 pass", "")  # 일반 Agent에는 pass가 없다
    dec = R_DEC.replace(" 지금 측정값 단계·N% 이상 개수는 pass to=data.", "")
    return (common + "\n" + R_DATA + "\n" + dec + "\n- " + R_LAW.replace(" 법을 묻지 않으면 pass.", "")
            + f"\n- 준비 중 기능({waiting})은 cannot(unsupported).")


AGENTS: dict[str, tuple[str, list[dict]]] = {
    "data": (R_COMMON + "\n" + R_DATA, [DATA, WHY_TOOL, INFO, REPORT, AGAIN, FORM, CANNOT, BASIS, EXPLAIN, PASS]),
    "decision": (R_COMMON + "\n" + R_DEC, [_dispatcher(DECISION_TOOLS, DEC_ONLY), AGAIN, FORM, CANNOT, BASIS, EXPLAIN, PASS]),
    "law": (R_LAW + _LAW_DOCS, [LAW, EXPLAIN_LAW, PASS]),
    "general": (_general_rules() + _LAW_DOCS, [DATA, WHY_TOOL, INFO, REPORT, _tool("q", "; ".join(f"{k}={v}" for k, v in DECISION_TOOLS.items()), {"tool": _st(list(DECISION_TOOLS)), **{k: COMMON[k] for k in ("scope", "name", "region", "pollutant")}, **DEC_ONLY}, ["tool"]), AGAIN, LAW, FORM, CANNOT, BASIS, EXPLAIN]),
}
TOOL_DOMAIN = {**{k: "data" for k in DATA_TOOLS}, **{k: "decision" for k in (*DECISION_TOOLS, *JUDGE_ALIASES)}, "search_law": "law",
               **{k: "data" for k in ("status_help", "month_card", "region_compare", "complaint", "compose")}}


def size_report() -> dict[str, int]:
    """호출마다 모델이 받는 규칙 + 도구 정의 글자 수(시험이 10% 안팎인지 본다)."""
    import json

    out = {k: len(r) + len(json.dumps(t, ensure_ascii=False)) for k, (r, t) in AGENTS.items()}
    out["supervisor"] = len(R_SUP) + len(json.dumps([ROUTE], ensure_ascii=False))
    return out
