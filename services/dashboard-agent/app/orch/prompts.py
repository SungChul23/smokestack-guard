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
DECISION_TOOLS = {"decision_status": "굴뚝·사업장 AI 판정(view: status 지금 · cause 왜 · history 지난 흐름 · check 예측 대 실측)", "forecast": "곧 넘을 곳 목록"}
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
    "scope": _st(SCOPES, "favorites는 사용자가 즐겨찾기·내 사업장·관심 굴뚝을 말했을 때만. 범위 말이 없으면 national"),
    "name": _st(d="쓴 이름 그대로+굴뚝 번호(겹치면 '1-2')"),
    "region": _st(),
    "period": _st(PER, "latest=지금, h72=최근 2~3일, week=지난 7일(일주일), this_week=이번 주(월~지금), last_week=지난주(월~일), month=이번 달, last_month=지난달."),
    "date": _st(d="YYYY-MM-DD, [날짜표]에서"),
    "date_from": _st(d="범위를 말할 때만"), "date_to": _st(), "time_from": _st(d="HH:MM"), "time_to": _st(), "days": {"type": "integer", "description": "'최근 N일'의 N"},
    "pollutant": _st(POLLUTANTS, "말하거나 이어 받을 때만"),
    "then": {"type": "object", "properties": {"tool": _st(CHAIN_TO), "pick": {"type": "integer"}, "period": _st(PER),
                                              "measure": _st(["last", "mean", "max", "min", "median", "stddev"]), "pollutant": _st(POLLUTANTS)}},
}
DATA_ONLY = {"measure": _st(["last", "mean", "max", "min", "median", "stddev", "ratio", "peak_time"]), "condition": _st(["exceed", "near"]), "threshold": {"type": "number"},
             "hours": {"type": "integer", "description": "급등을 볼 최근 N시간(말했을 때만)"},
             "min_stacks": {"type": "integer", "description": "굴뚝 N개 이상 사업장만(signal)"},
             "direction": _st(["high", "low"]), "metric": _st(["value", "ratio"]), "top_n": {"type": "integer"}, "query": _st(),
             "look": _st(["now", "any", "count", "duration", "new"], "기준 대비 현황에서 볼 것(말한 것만)"),
             "grade": _st(["주의", "경고", "위험", "초과"], "지금 측정값 단계로 셀 때(주의 70·경고 80·위험 90·초과 100%)"),
             "or_above": {"type": "boolean", "description": "grade 단계 이상 전부('경고 이상')"},
             "at_least": {"type": "boolean", "description": "'N% 이상' 숫자로 물을 때 threshold=N과 함께(초과 포함)"},
             "focus": _st(["empty", "stopped", "no_signal", "maintenance", "inspection", "checking", "not_monitored", "null_value", "no_row", "breaks"], "빈 칸 현황에서 사용자가 말한 것만(끊김 breaks, 가동중지 stopped, 미수신 no_signal, 점검 inspection, 보수 maintenance)"),
             "group_by": _st(["status", "sido", "sigungu", "site", "stack", "reason"]),
             "filter": {"type": "object", "properties": {  # 칸을 정의해 둔다(12-05: 자유 객체라 {only: no_data}로 뒤집어 씀)
                 "ratio_min": {"type": "number", "description": "기준% 이상(초과만 100,근접 90)"}, "ratio_max": {"type": "number"}, "rate_min": {"type": "number"}, "rate_max": {"type": "number"},
                 "region": _st(), "region_not": _st(), "no_data": _st(["exclude", "only"])}},
             "show": _st(["top5", "alerts", "rising"]), "compare_by": _st(["period", "target"]), "name_b": _st(), "period_a": _st(PER), "period_b": _st(PER), "since": _st(["evening", "midnight", "h6"])}
DEC_ONLY = {"view": _st(["status", "cause", "history", "check"]), "top_n": {"type": "integer"}}
STEPF = {"from_step": {"type": "integer", "description": "앞 호출(순번) 결과를 대상으로"}}  # 모아서 → 다음 도구(12-09, app/parts.py)

# 측정 자료 도구 하나(12-09, tool-redesign-draft C절): 겹치는 도구 16개 대신 칸만 고른다. 칸 → 내부 조회는 app/tools/semantic.py 한 곳
DATA = _tool("data", "측정 자료 조회. 칸만 고른다(비우면 막연한 상태)", {
    **COMMON,
    "pollutant": _st([*POLLUTANTS, "both"], "말하거나 이어 받을 때만. both=NOx·SOx 같이(물질별로 나란히)"),
    "metric": _st(semantic.METRICS, "ratio 기준 대비 %(기본) · value ppm(말할 때만) · grade 단계 · exceed 초과 · empty 빈 칸 · change 급등 · stacks 굴뚝 수"),
    "agg": _st(semantic.AGGS, "latest 지금 · peak_time 가장 높던 시각 · series 추이 · headroom 기준까지 여유 · count 횟수·개수 · any 한 번이라도 · longest 가장 오래 · new 새로 · rise 최근 급등"),
    "by": _st(semantic.BY, "stack 사업장 굴뚝들 · site·sido·sigungu 별 · hour_of_day 시간대별 · status 상태별"),
    "grade": _st(semantic.GRADES, "그 단계만(or_above면 그 이상)"), "or_above": {"type": "boolean"},
    "at_least": {"type": "number", "description": "'N% 이상' 숫자로 물을 때 N"},
    "near": {"type": "boolean", "description": "exceed에서 '근접(90% 이상)'을 물을 때"},
    "since": _st(["evening", "midnight", "h6"], "exceed new: 밤사이 기준"),
    "empty_reason": _st(semantic.EMPTY_REASONS, "말한 이유만"),
    "hours": {"type": "integer", "description": "change rise의 최근 N시간(말했을 때만)"},
    "sort": _st(["high", "low"]), "top_n": {"type": "integer"},
    "vs": {"type": "object", "properties": {"period_b": _st([*PER, "yesterday_same_time"]), "name_b": _st(), "same_region": {"type": "boolean"}},
           "description": "비교할 기간·대상·같은 지역 안 위치"},
    "limit_scale": {"type": "number", "description": "기준 배율 가정(0.9=10% 낮춤)"},
    "preset": _st(semantic.PRESETS, "화면 묶음: top5 우선 확인 5곳 · alerts 경고 목록·배지 · rising_notice 상승 추세 알림"),
    "filter": DATA_ONLY["filter"], **STEPF,
})
WHY_TOOL = _tool("why", "굴뚝 하나가 지금 왜 그 상태인지 측정값 근거(about=device: 측정기 이상 단서). AI의 이유는 판정 분야", {"name": COMMON["name"], "pollutant": COMMON["pollutant"], "about": _st(["now", "device"])}, ["name"])
INFO = _tool("info", "사업장·굴뚝 정보, 자료 시작(about=first_data), 이름 찾기(query)", {"name": COMMON["name"], "about": _st(["info", "first_data"]), "query": _st(d="이름을 모를 때 찾을 말")})
REPORT = _tool("report", "운영 요약 리포트", {"scope": _st(SCOPES), "name": _st(), "region": _st(), "date": _st(), "date_from": _st(), "date_to": _st(),
               "kind": _st(["daily", "today", "weekly", "monthly", "last_month", "date", "range"]), "pollutants": {"type": "array", "items": _st()},
               **STEPF})

FORM = _tool("request_form", "대상 굴뚝을 모를 때 폼으로 묻는다. 도구에 없는 기능은 그 카드 폼을 연다", {"card": _st(FORM_CARDS), "known": {"type": "object"}}, ["card"])
PASS = _tool("pass", "내 분야가 아닐 때", {"to": _st(["data", "decision", "law", "none"], "맞는 분야(decision AI 판정·예측, law 법령·조치), 모르면 none")})
AGAIN = _tool("again", "직전 호출을 바뀐 칸만 넣어 다시(나머지는 시스템이 그대로 이어 받음)", {"set": {"type": "object", "description": "바뀐 칸만(filter는 더해짐)"}}, ["set"])
WHY = ("out_of_scope", "unsupported", "unclear", "abuse", "sum", "future", "screen")
BASIS = _tool("last_basis", "직전 답이 어떤 기준(물질·기간·자료 시각)이었는지만 묻는 말('이거 NOx야?'·'며칠 치야?'). 값·순위·목록을 새로 묻는 말에는 쓰지 않는다. 문장은 시스템이 기록으로 쓴다", {})
CANNOT = _tool("cannot", "도구로 답할 수 없을 때(답 문장은 시스템이 쓴다)", {"why": _st(WHY, "future=오지 않은 기간, screen=화면 사용법"), "card": _st(d="가장 가까운 request_form card")}, ["why"])
LAW = _tool("search_law", "법령 문서 검색", {"query": _st(), "pollutant": _st(POLLUTANTS, "기준·농도를 물을 때만"),
                                          "situation": {"type": "array", "items": _st(list(law_situations.SITUATIONS)), "description": "상황을 물을 때 0~2개: " + law_situations.menu()},
                                          "docs": {"type": "array", "items": {"type": "string"}, "description": "[문서 목록]의 id 1~3개"}}, ["query"])
EXPLAIN = _tool("explain", "이 서비스 용어·기준의 뜻만 물을 때(자료 조회 아님). 답 문장은 시스템이 정해 둔 것을 쓴다",
                {"term": _st(list(TERM_HINTS), "; ".join(f"{k}={v}" for k, v in TERM_HINTS.items()))}, ["term"])  # 12-08, app/glossary.py
# 법령 Agent의 explain(12-08 측정: Haiku가 '초과하면 어떻게 돼?'·'정도검사 주기'·'무효자료 기준'에 법령 검색 대신 서비스 용어 explain을 골랐다).
# 법령 Agent에는 법과 맞닿은 서비스 말 두 개만 보인다. 나머지 서비스 말(단계·지금·상태 코드 등)은 데이터·판정 Agent 몫
EXPLAIN_LAW = _tool("explain", "이 서비스가 정한 말의 뜻만(초과와 법적 위반이 같은 말인지·TMS란). 법·규정이 정한 것(처분·해야 할 일·주기·기준·판정 방식·처리 절차)은 search_law",
                    {"term": _st(["exceed_vs_violation", "tms"], "exceed_vs_violation=" + TERM_HINTS["exceed_vs_violation"] + "; tms=" + TERM_HINTS["tms"])}, ["term"])
ROUTE = _tool("route", "분야", {"d": {"type": "array", "items": _st(["data", "decision", "law", "other", "out"])}}, ["d"])


def _dispatcher(tools: dict[str, str], extra: dict) -> dict:
    return _tool("q", "; ".join(f"{k}={v}" for k, v in tools.items()), {"tool": _st(list(tools)), **COMMON, **extra}, ["tool"])


R_COMMON = """도구만 고른다. 글은 쓰지 않는다(사용자에게 보이지 않는다). 답 문장은 시스템이 쓴다.
- 맞는 도구가 없으면 비슷한 도구로 바꾸지 말고 cannot(why: 범위 밖 out_of_scope · 없는 기능 unsupported · 뜻 모름 unclear · 욕설 abuse · 농도(ppm)를 더한 합계 sum).
- 값은 도구로만. 말 안 한 이름·날짜·지역은 비운다(기본값 있음).
- 대상: 질문 속 이름·범위 > [직전 대상] > 없으면 request_form.
- '2위·세 번째'는 [보여 준 대상] 순번, '처음 본'은 [본 대상 순서] 순번의 이름을 name에.
- 날짜는 [날짜표]에서 고른다. '지금'은 period=latest.
- 단계·등급·AI 사전 예측·판단 보류·근접·기준 대비 %·'지금'·초과와 위반의 차이 같은 말의 뜻만 물으면(자료 조회 아님) explain(term).
- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass."""
R_DATA = """- 측정 자료는 data 하나로 칸만 고른다. 범위 말 없는 목록은 전국. 목록·개수·순위에 [직전 대상]을 넣는 것은 '그·이·여기·그 사업장'처럼 가리키거나 이어 물을 때만.
- 묻는 것이 둘이면 data를 둘 부른다. 'N위·첫 번째 굴뚝의 X'는 data + then{tool, pick: N}.
- 이름을 말했으면 name에. 사업장 굴뚝들(비교·전부)은 name=사업장 + by=stack.
- 값이 비는 것(끊김·공백·미수신·가동중지·점검·보수·값 없음·왜 비었나·언제부터)은 metric=empty. 이유를 말했으면 empty_reason.
- 직전 답을 조건만 바꿔 다시 보는 말('그중 80% 넘는 것만'·'경기도만'·'SOx로'·'어제로')은 again{set: 바뀐 칸}(거르기는 filter).
- 농도 합계만 cannot(sum). 내일·다음 주처럼 아직 오지 않은 기간은 cannot(future)(AI 판정은 60분 안만). 'N일~M일'·'N시부터'처럼 세세한 범위만 date_from·date_to·time_from·time_to, 아니면 period."""
R_DEC = """- AI 판정·예측·'곧 넘을'은 이 분야. 여러 곳 목록은 forecast, 굴뚝·사업장 하나는 decision_status.
- 60분보다 먼 앞날(내일·다음 주)은 cannot(future).
- '지금 주의·경고·위험 단계(인/이상) 몇 곳'·'N% 이상 몇 곳'처럼 지금 측정값을 묻는 말은 이 분야가 아니다(pass to=data)."""
R_LAW = "질문 중 법·규정이 정해 둔 것을 묻는 부분(그러면 어떻게 되나·해야 할 일·처분·과태료·의무·대상인가·법의 기준·규정이 있나·조문 원문)은 search_law를 꼭 부른다(나머지는 다른 Agent). 글로 설명하지 않는다. 말 안 한 조항·수치는 넣지 않는다. 초과와 법적 위반이 같은 말인지·TMS란 같은 이 서비스 말의 뜻만 explain. 법·규정을 묻는 부분이 하나도 없을 때만 pass."
# 법령 Agent만: 지식 기반 문서 목록에서 답할 문서를 고른다(12-06 검색 시험: 사용자 말과 법령 말이 달라 엉뚱한 문서가 오던 것. 문서 제목에 법령 말이 있다)
_LAW_DOCS = """
- 상황(무엇을 했나·무엇이 넘었나·무엇을 안 했나)을 물으면 situation에서 맞는 뜻을 0~2개 고른다. 법 자체(조문·별표·규정이 있나·원문)를 물으면 비운다.
- query에는 질문의 상황과 묻는 것(횟수·기간·금액·처리 방법)을 법령 용어로 쓴다. 용어: TMS=굴뚝 자동측정기기, NOx=질소산화물, SOx=황산화물, 초과=배출허용기준 초과, 영업정지=조업정지.
- docs에는 아래 [문서 목록]에서 답이 있을 문서 id를 1~3개 고른다(먼저 찾을 힌트).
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
    common = R_COMMON.replace("\n- 질문 중 내 분야 부분만 도구로 한다(나머지는 다른 Agent). 내 분야가 하나도 없으면 pass.", "")
    return (common + "\n" + R_DATA + "\n" + R_DEC + "\n- " + R_LAW.replace(" 내 분야가 하나도 없으면 pass.", "")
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
