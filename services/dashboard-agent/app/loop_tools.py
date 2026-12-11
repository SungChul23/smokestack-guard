"""반복형 에이전트의 도구 8개(12-10): 모델이 보는 이름·설명·칸과, 칸 검사 → 기존 조회로 옮기기.

- 설명은 무엇을 하는지, 언제 쓰는지, 언제 쓰지 않고 무엇을 대신 쓰는지, 한계, 예시를 적는다(Converse 도구 정의에는 예시 칸이 없어 설명에 넣는다).
- 틀린 답 하나를 막으려고 문장을 덧대지 않는다. 길이는 tests/test_loop_agent.py가 묶는다.
- 칸이 틀리면 조회하지 않고 이유(BadCall)를 모델에게 돌려준다. 모델이 고쳐서 다시 부른다.
- 모델은 SQL·시간 계산·단계 판정을 하지 않는다. 이름 → id, 기간 → 시각은 코드가 한다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.law_situations import SANCTIONS, map_mode, menu, situation_names
from app.tools.core import ALL_ITEMS

# 한 번에 여러 가지를 물었을 때 조회를 빠뜨리지 않게(12-10): 모델이 첫 조회에 함께 물은 것을 적고, 남은 것은 코드가 센다
ASKED = {"trend": "추이(data_query, by=time이나 day)", "info": "사업장 정보(data_info)", "prediction": "AI 예측(ai_prediction)", "law": "법령(doc_search_law)", "report": "보고서(make_report)"}


def covers(name: str, a: dict[str, Any]) -> str | None:
    """이 호출이 ASKED의 무엇을 보나."""
    if name == "data_query":
        return "trend" if a.get("by") in _TIME_BY or a.get("metric") == "change" else None
    return {"data_info": "info", "ai_prediction": "prediction", "doc_search_law": "law", "make_report": "report"}.get(name)


class BadCall(ValueError):
    """칸이 맞지 않는다. 글은 모델이 읽는 이유."""


ITEMS = ["nox", "sox", "dust", "hcl", "co", "nh3", "hf"]
PERIODS = ["latest", "today", "yesterday", "week", "this_week", "last_week", "month", "last_month"]
STAGES = ["정상", "주의", "경고", "위험", "초과", "주의 이상", "경고 이상", "위험 이상", "값 없음"]
# 지표 → 조립 조회(compose)의 (무엇을, 어떻게 모아). FACTS는 사실 조회(app/tools/queries_facts.py)가 답한다
METRICS: dict[str, tuple[str, str]] = {
    "latest_ratio": ("ratio", "latest"), "avg_ratio": ("ratio", "mean"), "max_ratio": ("ratio", "max"), "lowest_ratio": ("ratio", "min"),
    "latest_value": ("value", "latest"), "avg_value": ("value", "mean"), "max_value": ("value", "max"),
    "stage_count": ("stages", ""), "events": ("events", ""), "events_new": ("exceed", "new"), "missing": ("missing", ""),
    "change": ("change", "between"), "surge": ("change", "rise"), "needs_check": ("needs_check", ""),
}
FACTS = ("stages", "events", "missing", "needs_check")
REASON = {"가동중지": "stopped", "확인중": "checking", "미수신": "no_signal", "보수중": "maintenance", "점검중": "inspection", "미측정": "not_monitored"}
ORDER = ["times", "total", "longest"]
BY = ["stack", "site", "sido", "sigungu", "day", "hour_of_day", "time"]
_TIME_BY = ("time", "day", "hour_of_day")
COMPARE = ["yesterday_same_time", "yesterday", "last_week", "last_month"]
GUIDE = ["how_to", "stages", "ratio", "now_lag", "hold", "near", "status_codes", "exceed_vs_violation", "ai_prediction", "prediction_limits", "tms", "items", "screen", "cctv"]
NO_LOOKUP = ["need_target", "unclear", "greeting", "out_of_scope", "about_previous"]


def _s(desc: str, enum: list[str] | None = None) -> dict[str, Any]:
    return {"type": "string", "description": desc, **({"enum": enum} if enum else {})}


_TARGET = _s("사업장이나 굴뚝 이름. 말한 그대로. '거기'·'그 굴뚝'이면 앞 대화의 이름.")
_REGION = _s("시·도나 시·군·구 이름(예: '경기도', '울산 남구').")
_NAMES = _s("이름에 이 말이 든 사업장 전부('하나 계열 전부', '소각장들'). 한 곳이면 target.")
# 같은 칸의 긴 설명은 data_status·data_query에만 두고 다른 도구는 짧게 가리킨다(고정 글을 줄인다)
_TARGET2 = _s("사업장·굴뚝 이름.")
_REGION2 = _s("시·도나 시·군·구 이름.")
_FAV = {"type": "boolean", "description": "'내 즐겨찾기'를 말했을 때만."}
_ITEM = _s("측정 물질. dust는 TSP(먼지). 말하지 않으면 비운다(모두 본다).", ITEMS)
_ITEM2_ALL = _s("측정 물질.", ITEMS)
_ITEM2 = _s("예측 물질. 비우면 둘 다.", ["nox", "sox"])
_PERIOD = _s("기간. latest=가장 최근 30분 칸('지금'), week='일주일'·'최근 7일'(어제까지 7일), last_week='지난주'(월~일), month=이번 달. "
             "날짜를 말하면 date_from을 쓴다.", PERIODS)
_FROM = _s("시작 날짜 YYYY-MM-DD. 하루면 이것만 쓴다.")
_TO = _s("끝 날짜(그날 포함) YYYY-MM-DD. 한 번에 최대 31일.")

# (이름, 설명, 칸, 꼭 있어야 하는 칸)
# 법령 상황 칸: 지도 방식(app/law_situations.map_mode)에 따라 이름·설명이 다르다. 프로세스가 뜰 때 한 번 정한다(캐시가 깨지지 않게)
_SIT_DESC = {
    "v1": "상황. exceed=넘으면 받는 명령, exceed_judge=몇 번·몇 시간 넘어야 처분인가, charge=초과율별 부과금·벌금.",
    "act": "사용자가 말한 일(행위). 고른 행위에 걸리는 처분·부과금·과태료·벌칙을 모두 찾는다. 벌금·과태료 같은 제재 이름이 아니라 무슨 일이 있었는지로 고른다. 고른 행위의 근거가 늘 함께 들어가니, 맞는 행위가 없으면 비운다.",
    "act_sanction": "사용자가 말한 일(행위). 벌금·과태료 같은 제재 이름이 아니라 무슨 일이 있었는지로 고른다. 맞는 행위가 없으면 비운다. 제재는 sanction 칸에.",
}
_MODE = map_mode()
_SITUATION = {"type": "array", "items": {"type": "string", "enum": situation_names(_MODE)}, "maxItems": 2,
              "description": _SIT_DESC[_MODE] + ("" if _MODE == "v1" else " " + menu(_MODE))}
_SANCTION = {"sanction": {"type": "array", "items": {"type": "string", "enum": list(SANCTIONS)}, "maxItems": 2,
                          "description": "사용자가 물은 제재. 벌금은 벌칙. 묻지 않았으면 비운다(그 행위의 제재를 모두 본다)."}} if _MODE == "act_sanction" else {}

TOOLS: list[tuple[str, str, dict[str, Any], list[str]]] = [
    ("data_status",
     "사업장이나 굴뚝 하나의 지금 상태를 본다. 재는 물질마다 최신 값, 허용기준, 기준 대비 %, 단계, 측정 상태, 측정 시각을 돌려준다. "
     "'가나에너지 지금 어때?', '1번 굴뚝 NOx 값', '왜 값이 안 나와?'처럼 이름을 말하고 현재를 물을 때 쓴다. "
     "어제·지난주 같은 지난 기간이나 여러 곳·순위는 data_query를 쓴다. 최신 칸이 정상이 아니면 값 대신 상태와 마지막 정상 값이 온다. "
     '예: {"target":"가나에너지 1번 굴뚝","item":"nox"}',
     {"target": _TARGET, "item": _ITEM}, []),
    ("data_query",
     "실측 자료를 기간·장소·지표로 집계한다. 순위, 조건에 맞는 곳, 몇 곳·몇 번, 추이, 지역별 묶기, 두 시점 비교에 쓴다. "
     "장소 칸(target·name_contains·region·favorites)은 하나만 쓰고, 모두 비우면 전국이다. "
     "'지금 초과한 곳'은 latest_ratio에 stage=초과, '넘었거나 가까운 곳'은 stage=위험 이상, '어제 초과한 곳'·'경고 몇 번'은 events에 stage다. '가장 높은 곳'은 ratio 지표로 본다(허용기준이 굴뚝마다 다르다). "
     "한 곳의 현재는 data_status, 앞으로 넘을 곳은 ai_prediction이다. 두 장소 비교는 장소마다 한 번씩 부른다. "
     "\n"
     '예: 일주일 동안 경기도에서 초과가 잦은 굴뚝 5곳 → {"region":"경기도","period":"week","metric":"events","stage":"초과","limit":5}\n'
     '예: 지금 정상인 굴뚝 → {"metric":"latest_ratio","stage":"정상"}\n'
     '예: 가나에너지 1번 굴뚝 3일 NOx 추이 → {"target":"가나에너지 1번 굴뚝","item":"nox","last_hours":72,"metric":"avg_ratio","by":"time"}',
     {"asked": {"type": "array", "items": {"type": "string", "enum": list(ASKED)}, "maxItems": len(ASKED),
                "description": "함께 물은 것 모두. trend=추이, info=사업장 정보, prediction=예측, law=법령·벌금, report=보고서. 없으면 []."},
      "metric": _s("*_ratio=허용기준 대비 %, *_value=농도(latest=최신 칸, avg=평균, max=최고, lowest=최저). stage_count=단계별 굴뚝 수. "
                   "events=stage나 %에 든 횟수·칸 수·지속 시간(비우면 초과), events_new=기간에 새로 초과한 곳. missing=값이 끊긴 횟수·빈 칸·비율·가장 긴 구간. "
                   "change=기간 처음과 끝의 차이, surge=급등해 지금도 높은 곳('상승 조짐'). needs_check=지금 확인할 굴뚝(실측 위험 이상과 AI 사전 예측).", list(METRICS)),
      "target": _TARGET, "name_contains": _NAMES, "region": _REGION, "favorites": _FAV, "item": _ITEM, "period": _PERIOD, "date_from": _FROM, "date_to": _TO,
      "time_from": _s("시작 시각 HH:MM."), "time_to": _s("끝 시각. 시각 하나('어제 오후 3시')면 time_from과 같게 쓴다."),
      "last_hours": {"type": "integer", "minimum": 1, "maximum": 168, "description": "최근 몇 시간(3일이면 72)."},
      "by": _s("묶는 단위. 비우면 굴뚝별. site는 사업장을 물었을 때. time=시간 흐름(추이), hour_of_day=0~23시별.", BY),
      "stage": _s("이 단계인 곳만. ratio 지표·events·surge에 쓴다. 정상=재는 물질이 모두 정상.", STAGES),
      "at_least_pct": {"type": "number", "description": "기준 대비 이 % 이상. 숫자를 말했을 때만."},
      "below_pct": {"type": "number", "description": "기준 대비 이 % 미만. max_ratio와 쓰면 기간 내내 미만이던 곳."},
      "order_by": _s("events·missing의 순서. times=횟수, total=칸 수, longest=가장 긴 구간.", ORDER),
      "missing_reason": _s("missing에서 이 상태만. '안 보내는 곳'=미수신.", list(REASON)),
      "sort": _s("비우면 큰 값부터.", ["high", "low"]),
      "limit": {"type": "integer", "minimum": 1, "maximum": 40, "description": "몇 개만. 개수를 말했을 때만."},
      "compare_to": _s("이 시점과 견준다. '어제보다'·'지난주보다'라고 말했을 때만.", COMPARE)},
     ["metric", "asked"]),
    ("data_info",
     "변하지 않는 기준 정보를 본다. 주소, 허용기준, 사업장·굴뚝의 목록과 수, 자료가 언제부터 있는지를 돌려준다. "
     "'허용기준이 얼마야?', '이천에 어떤 사업장이 있어?', '경기도에 굴뚝 몇 개야?'처럼 물을 때 쓴다. 측정값이나 초과 여부는 없으니 data_status나 data_query를 쓴다. "
     '예: {"about":"site","target":"가나에너지"}',
     {"about": _s("site=사업장 하나의 주소·굴뚝·허용기준(target 필요), list=사업장 목록과 굴뚝 수, count=사업장·굴뚝 수(장소를 비우면 전국), first_data=굴뚝 자료의 시작 시각(target 필요).",
                  ["site", "list", "count", "first_data"]),
      "target": _TARGET2, "name_contains": _s("list에서 이름에 이 말이 든 사업장."), "region": _REGION2, "item": _ITEM2_ALL,
      "min_stacks": {"type": "integer", "minimum": 1, "maximum": 100, "description": "list에서 굴뚝이 이 수 이상인 사업장만."}}, ["about"]),
    ("ai_prediction",
     "AI 모델이 판정 시각부터 60분 안에 위험 단계에 들어설지 예측한 결과를 본다. 물질은 NOx와 SOx뿐이다. "
     "target을 쓰면 그곳의 최신 판정이고, 비우면 곧 위험해질 것으로 예측된 곳의 목록이다. "
     "'곧 넘을 것 같은 곳', 'AI는 어떻게 봐?', '예측 근거가 뭐야?', '예측이 맞았어?'에 쓴다. 이미 넘은 곳은 data_query를 쓴다. "
     "다른 물질, 60분보다 먼 앞날, 주의·경고 진입은 예측이 없다. "
     '예: {"region":"울산"} 또는 {"target":"가나에너지 1번 굴뚝","view":"cause"}',
     {"target": _TARGET2, "region": _REGION2, "favorites": _FAV, "item": _ITEM2,
      "view": _s("now=최신 판정(기본), cause=모델이 본 근거, history=판정이 바뀐 흐름, check=예측과 그 뒤 실측 비교. now가 아니면 target이 필요하다.", ["now", "cause", "history", "check"]),
      "limit": {"type": "integer", "minimum": 1, "maximum": 30, "description": "몇 곳만."},
      "period": _s("history·check의 기간. 비우면 오늘.", PERIODS[1:])}, []),
    ("doc_search_law",
     "대기환경보전법령과 굴뚝 자동측정기기 업무편람에서 근거를 찾아 요약과 출처를 돌려준다. "
     "벌금·과태료·부과금, 개선명령, 위반 여부, 신고 기한, 측정기기 관리 의무, 초과했을 때 해야 할 일처럼 법이 정한 것을 물을 때 쓴다. 측정값과 함께 물으면 data 도구와 같이 부른다. "
     "법령·고시·규정에 적힌 내용(조문·별표)과 '꼭 해야 하나'처럼 의무를 묻는 말도 여기다. 서비스 화면의 말뜻은 service_guide를 쓰고, 둘 다 물으면 같이 부른다.",
     {"question": _s("사용자가 물은 법령 부분을 한 문장으로. 사용자가 묻지 않은 것(기한·금액 등)을 더하지 않는다. '그럼 과태료는?'처럼 줄인 말은 앞 대화의 주제를 넣어 풀어 쓴다."),
      "situation": _SITUATION,
      "ratio_pct": {"type": "number", "description": "부과금을 물은 값의 기준 대비 %."}, **_SANCTION}, ["question"]),
    ("service_guide",
     "이 서비스의 사용법과 쓰는 말·기준의 뜻을 돌려준다. 단계 기준, 자료 지연, 상태 코드, AI 예측의 한계, 측정 물질, 화면, CCTV를 다룬다. "
     "'뭘 물어볼 수 있어?', '경고는 몇 %부터야?', '왜 자료가 늦어?', '미수신이 뭐야?'에 쓴다. 기억으로 답하지 않는다. "
     "사용자가 그 말의 뜻을 물을 때만 쓴다(질문에 나온 말을 풀려고 부르지 않는다). 법령·규정에 적힌 내용과 벌금·처분·의무는 doc_search_law를, 어떤 굴뚝이 지금 그 단계인지는 data_query를 쓴다. "
     '예: {"topic":"stages"}',
     {"topic": _s("how_to=할 수 있는 일, stages=주의·경고·위험·초과의 기준과 차이, ratio=기준 대비 %·30분 평균, now_lag='지금'과 자료 지연, hold=판단 보류·값 없음, near=근접, status_codes=점검·미수신 등 상태 코드, "
                  "exceed_vs_violation=초과와 위반의 차이, ai_prediction=AI 사전 예측의 뜻, prediction_limits=예측을 믿어도 되는지, tms=굴뚝 TMS란, items=측정 물질의 뜻·약자·생기는 까닭, screen=화면 메뉴·버튼·튜토리얼·대화 기록, cctv=CCTV·굴뚝 연기(흰 연기).", GUIDE)}, ["topic"]),
    ("make_report",
     "기간 운영 요약 리포트를 만든다. 수신률, 초과, 최고값, 빈 구간을 한 번에 정리하고 PDF와 CSV로 받는다. "
     "'리포트 만들어줘', '보고서 알려줘'처럼 문서를 달라고 할 때 쓴다. 기간을 말하지 않아도 되묻지 않고 비워서 부른다(어제). 숫자 하나나 목록만 물으면 data_query를 쓴다. "
     "장소는 함께 물은 곳을 쓰고, 없으면 비운다(전국). 표에는 물질을 두 가지까지 넣고 나머지는 요약과 CSV에 들어간다. "
     '예: {"target":"가나에너지","period":"week"}',
     {"target": _TARGET2, "region": _REGION2, "favorites": _FAV,
      "period": _s("리포트 기간. 비우면 어제.", ["yesterday", "today", "week", "month", "last_month"]),
      "date_from": _s("시작 날짜."), "date_to": _s("끝 날짜."),
      "items": {"type": "array", "items": {"type": "string", "enum": ITEMS}, "maxItems": 2, "description": "표에 넣을 물질. 물질을 골랐을 때만."}}, []),
    ("no_lookup",
     "조회 없이 답하거나, 어느 곳인지 몰라 물어야 할 때 쓴다. message가 사용자에게 그대로 보이고 차례가 끝난다. "
     "'이 굴뚝'·'특정 사업장'처럼 한 곳을 가리키는데 앞 대화에 이름이 없으면 need_target이다. 화면이 폼으로 묻는다. 함께 물은 다른 것은 그 도구를 같이 부른다. "
     "측정값·법령·용어를 물으면 쓰지 않는다. "
     "앞 대화에 없는 숫자나 사실을 message에 쓰지 않는다. "
     '예: {"reason":"greeting","message":"안녕하세요. 어떤 굴뚝이 궁금하십니까?"}',
     {"reason": _s("need_target=가리킨 굴뚝·사업장의 이름을 모름, unclear=뜻을 알 수 없음, greeting=인사·감사뿐, out_of_scope=볼 수 없거나 조회·안내가 아닌 부탁(배출량·합계, 값·기록 바꾸기), about_previous=앞 답에 대한 말.", NO_LOOKUP),
      "message": _s("사용자에게 보일 한국어 답. need_target이면 비운다.")}, ["reason"]),
]
_BY_NAME = {t[0]: t for t in TOOLS}


_CODE_ONLY = ("minimum", "maximum", "maxItems")  # 범위는 코드가 보고 이유를 돌려준다(check). 고정 글에는 넣지 않는다


def tool_specs() -> list[dict[str, Any]]:
    return [{"toolSpec": {"name": n, "description": d, "inputSchema": {"json": {"type": "object", "properties": {k: {x: y for x, y in v.items() if x not in _CODE_ONLY} for k, v in p.items()}, **({"required": req} if req else {})}}}}
            for n, d, p, req in TOOLS]


# ── 칸 검사 ────────────────────────────────────────────
def check(name: str, a: Any) -> dict[str, Any]:
    """빈 칸은 빼고 이름·형식·허용 값을 본다."""
    if name not in _BY_NAME:
        raise BadCall(f"없는 도구: {name}. 쓸 수 있는 도구: {', '.join(_BY_NAME)}")
    _n, _d, props, req = _BY_NAME[name]
    if not isinstance(a, dict):
        raise BadCall("입력은 칸 이름과 값의 묶음이어야 한다.")
    a = {k: (v.strip() if isinstance(v, str) else v) for k, v in a.items()}
    a = {k: v for k, v in a.items() if v not in (None, "", [], {}, False)}
    if unknown := [k for k in a if k not in props]:
        raise BadCall(f"{name}에 없는 칸: {', '.join(unknown)}. 쓸 수 있는 칸: {', '.join(props)}")
    if lack := [k for k in req if k not in a and k != "asked"]:  # asked는 빈 목록이 보통이다
        raise BadCall(f"꼭 있어야 하는 칸이 없다: {', '.join(lack)}")
    for k, v in a.items():
        p = props[k]
        kind = p["type"]
        ok = {"string": isinstance(v, str), "boolean": isinstance(v, bool), "integer": isinstance(v, int) and not isinstance(v, bool),
              "number": isinstance(v, (int, float)) and not isinstance(v, bool), "array": isinstance(v, list)}[kind]
        if not ok:
            raise BadCall(f"{k}의 형식이 다르다({kind}여야 한다).")
        allowed = p.get("enum") or (p.get("items") or {}).get("enum")
        if allowed and (bad := [x for x in (v if isinstance(v, list) else [v]) if x not in allowed]):
            raise BadCall(f"{k}에 쓸 수 없는 값: {bad[0]}. 쓸 수 있는 값: {', '.join(allowed)}")
        if k in ("date_from", "date_to"):
            try:
                date.fromisoformat(v)
            except ValueError as e:
                raise BadCall(f"{k}는 YYYY-MM-DD로 쓴다.") from e
        if kind == "integer" and not p["minimum"] <= v <= p["maximum"]:
            raise BadCall(f"{k}는 {p['minimum']}~{p['maximum']}이다.")
        if kind == "array" and len(v) > p["maxItems"]:
            raise BadCall(f"{k}는 {p['maxItems']}개까지다.")
    if len(places := [k for k in ("target", "name_contains", "region", "favorites") if k in a]) > 1:
        raise BadCall(f"{'·'.join(places)} 중 하나만 쓴다.")
    if a.get("date_to") and not a.get("date_from"):
        raise BadCall("date_to를 쓰려면 date_from도 쓴다.")
    if a.get("period") and a.get("date_from"):
        raise BadCall("period와 date_from 중 하나만 쓴다.")
    if a.get("last_hours") and (both := [k for k in ("period", "date_from", "time_from", "time_to") if k in a]):
        raise BadCall(f"last_hours는 {'·'.join(both)}와 함께 쓰지 않는다.")
    if a.get("time_from") and a.get("time_from") == a.get("time_to"):  # 시작과 끝이 같은 시각 = 그 시각 한 칸
        a["at_time"] = a.pop("time_from")
        a.pop("time_to")
    if a.get("at_time") and a.get("date_to", a.get("date_from")) != a.get("date_from"):
        raise BadCall("시각 하나는 하루만 본다. 날마다 한 번씩 부르거나 by=day를 쓴다.")
    if (a.get("time_from") or a.get("time_to") or a.get("at_time")) and a.get("period") not in (None, "today", "yesterday"):
        raise BadCall("시각은 today·yesterday나 date_from과 함께 쓴다.")
    return a


# ── 모델 칸 → 기존 조회 ────────────────────────────────
def _scope(a: dict[str, Any]) -> dict[str, Any]:
    from app.tools.plan_call import split_name_code

    if a.get("target"):
        return {"scope": "stack_named" if split_name_code(a["target"])[1] else "site_named", "name": a["target"]}
    if a.get("name_contains"):
        return {"scope": "sites_named", "name": a["name_contains"]}
    if a.get("region"):
        return {"scope": "region", "region": a["region"]}
    return {"scope": "favorites" if a.get("favorites") else "national"}


def _when(a: dict[str, Any]) -> dict[str, Any]:
    return {k: a[k] for k in ("period", "date_from", "date_to", "time_from", "time_to", "at_time", "last_hours") if k in a}


def _ask_target(a: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """대상이 꼭 있어야 하는데 비었다: 화면의 값 조회 폼이 대상을 받는다."""
    return [("value", {"scope": "stack_named", "name": "", "period": "latest", **({"pollutant": a["item"]} if a.get("item") else {})})]


def _stage(a: dict[str, Any]) -> dict[str, Any]:
    if not a.get("stage"):
        return {}
    word = a["stage"].removesuffix(" 이상")
    return {"grade": word, "or_above": word != a["stage"]}


def _fit(a: dict[str, Any]) -> None:
    """지표와 맞지 않는 칸은 이유를 돌려준다(말없이 버리지 않는다)."""
    if a.get("stage") and a["metric"] in ("latest_ratio", "stage_count"):  # 지금 그 단계인 곳: 견주면 두 시점의 단계별 수, 아니면 목록(수도 함께)
        a["metric"] = "stage_count" if a.get("compare_to") else "latest_ratio"
    m, by = a["metric"], a.get("by", "")
    cond = [k for k in ("stage", "at_least_pct", "below_pct") if a.get(k) is not None]
    if cond and not (m.endswith("_ratio") or m == "events" or m in ("stage_count", "surge") and cond == ["stage"]):
        raise BadCall(f"{'·'.join(cond)}는 ratio 지표와 events에만 쓴다(stage는 surge에도). 지금 그 단계인 곳의 수와 목록은 latest_ratio에 stage를 쓴다.")
    if a.get("stage") and (len(cond) > 1 or m == "lowest_ratio"):
        raise BadCall("stage는 at_least_pct·below_pct나 lowest_ratio와 함께 쓰지 않는다.")
    if a.get("stage") in ("정상", "값 없음") and (m not in ("latest_ratio", "max_ratio", "stage_count") or by not in ("", "stack")):
        raise BadCall("정상·값 없음은 latest_ratio(지금)나 max_ratio(기간 내내)로 굴뚝 목록을 볼 때만 쓴다.")
    if cond and a.get("compare_to") and m.endswith("_ratio"):  # 한쪽만 걸러서는 그때의 수를 알 수 없다
        raise BadCall("조건에 맞는 수를 두 시점으로 견주려면 events에 같은 조건과 compare_to를 쓴다.")
    if a.get("at_least_pct") is not None and a.get("below_pct") is not None and a["below_pct"] <= a["at_least_pct"]:
        raise BadCall("below_pct는 at_least_pct보다 커야 한다.")
    if a.get("order_by") and m not in ("events", "missing"):
        raise BadCall("order_by는 events·missing에만 쓴다.")
    if a.get("missing_reason") and m != "missing":
        raise BadCall("missing_reason은 metric=missing에만 쓴다.")
    if a.get("sort") == "low" and m in ("events", "missing"):
        raise BadCall("events·missing은 많은 순서로만 본다. 없던 곳은 max_ratio에 below_pct를 쓴다.")
    if m.startswith("latest_") and not a.get("at_time") and (a.get("period") not in (None, "latest", "today") or _when(a).keys() - {"period"}):
        raise BadCall(f"{m}는 가장 최근 칸이나 시각 하나(time_from=time_to)만 본다. 기간은 avg_·max_ 지표를 쓰고, 흐름은 by=time을 함께 쓴다.")
    if by == "time" and m in ("events", "missing") or by in _TIME_BY and m not in ("avg_ratio", "max_ratio", "lowest_ratio", "avg_value", "max_value", "events"):
        raise BadCall(f"{m}은 by={by}로 묶을 수 없다. 시간으로 묶는 것은 avg_ratio·max_ratio·lowest_ratio·avg_value·max_value이고, events는 day·hour_of_day로 묶는다.")
    if m == "stage_count" and by == "stack":
        raise BadCall("stage_count의 by는 비우거나 site·sido·sigungu다. 굴뚝 목록은 latest_ratio에 stage를 쓴다.")
    if m == "needs_check" and (by not in ("", "stack") or a.get("compare_to") or a.get("period") not in (None, "latest", "today") or _when(a).keys() - {"period"}):
        raise BadCall("needs_check는 지금의 굴뚝 목록만 본다. by·compare_to·지난 기간을 쓰지 않는다.")
    if a.get("compare_to"):
        if m == "stage_count" and (by or a["compare_to"] not in ("yesterday", "yesterday_same_time")):
            raise BadCall("stage_count의 compare_to는 묶지 않은 전체를 yesterday_same_time과만 견준다.")
        if by == "time" or m in ("surge", "events_new"):
            raise BadCall("compare_to는 by=time·surge·events_new와 함께 쓰지 않는다. 기간마다 한 번씩 부른다.")
    if m == "surge" and (_when(a).keys() - {"period", "last_hours"} or a.get("period") not in (None, "latest", "today") or a.get("last_hours", 1) > 24 or by not in ("", "stack")):
        raise BadCall("surge는 최근 24시간 안의 굴뚝별 급등만 본다. 다른 기간의 변화는 metric=change를 쓴다.")


def _one_per_stack(a: dict[str, Any]) -> bool:
    """여러 곳을 줄 세우면 굴뚝마다 한 줄. 이름을 말한 곳은 물질마다 본다(개수를 말한 사업장 안 순위는 한 줄씩)."""
    return not a.get("target") or bool(a.get("limit")) and _scope(a)["scope"] == "site_named"


def _facts_call(tool: str, a: dict[str, Any], out: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """발생·끊김·단계별 수·확인 요망."""
    if tool == "needs_check":
        return [(tool, {k: v for k, v in out.items() if k != "period"})]
    if a.get("by"):
        out["by"] = a["by"]
    if tool != "stages" and len(out["items"]) > 1 and a.get("by", "stack") == "stack" and not _one_per_stack(a):
        out["by"] = "stack_item"
    if tool == "stages":
        if out.get("period") == "today" and "at_time" not in out:  # 단계는 최신 칸의 것이다
            out["period"] = "latest"
        return [(tool, {**out, **_stage(a), **({"period_b": "yesterday_same_time"} if a.get("compare_to") else {})})]
    if tool == "events":
        out.update(_stage(a))
    out.update({to: a[k] for k, to in (("at_least_pct", "at_least"), ("below_pct", "below"), ("order_by", "order"), ("limit", "top_n")) if a.get(k) is not None})
    if a.get("missing_reason"):
        out["empty_reason"] = REASON[a["missing_reason"]]
    if not a.get("compare_to"):
        return [(tool, out)]
    now = a.get("period") in (None, "latest", "today") and not a.get("date_from")
    if a["compare_to"] == "yesterday_same_time" or a["compare_to"] == "yesterday" and now:  # 오늘은 아직 끝나지 않았다: 어제도 같은 시각까지만
        return [(tool, out), (tool, {**out, "day_before": True})]
    when = _when(a)
    return [(tool, out), (tool, {**{k: v for k, v in out.items() if k not in when}, "period": a["compare_to"]})]


def _data_query(a: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    _fit(a)
    metric, agg = METRICS[a["metric"]]
    by = a.get("by", "")
    scope = _scope(a)
    if agg == "rise":
        hours = {"hours": a["last_hours"]} if a.get("last_hours") else ({"hours": 24} if a.get("period") == "today" else {})
        top = {"top_n": a["limit"]} if a.get("limit") else {}
        return [("surge", {**scope, "pollutant": i, **hours, **_stage(a), **top, "still": True}) for i in ([a["item"]] if a.get("item") else ["nox", "sox"])]
    code = {"dust": "tsp"}.get(a.get("item", ""), a.get("item"))
    if metric in FACTS:
        return _facts_call(metric, a, {**scope, "items": [code] if code else list(ALL_ITEMS), **_when(a)})
    if agg == "latest" and not a.get("at_time"):
        a = {**a, "period": "latest"}
    below, stage = a.get("below_pct"), a.get("stage")
    if by in ("", "stack") and not a.get("compare_to") and a["metric"] in ("latest_ratio", "max_ratio") and (stage in ("정상", "값 없음") or stage in ("주의", "경고", "위험") and agg == "latest" or below is not None and a.get("at_least_pct") is None):
        # 굴뚝 하나를 재는 물질 전체로 본다(stage_count와 같은 수): 정상(모두 정상) · 값 없음 · 단계 하나 · 내내 몇 % 미만
        pick = {"below": below if below is not None else 70} if below is not None or stage == "정상" and agg == "max" else {"grade": stage}
        more = {to: a[k] for k, to in (("sort", "sort"), ("limit", "top_n")) if a.get(k) is not None}
        return [("stages", {**scope, "items": [code] if code else list(ALL_ITEMS), **({} if _when(a) else {"period": "today"}), **_when(a), **pick, **more})]
    # 물질을 말하지 않으면 모두. 여러 곳의 농도·시간 흐름은 물질을 섞을 수 없어 NOx로 본다(결과 제목에 물질이 나온다)
    one = by in _TIME_BY or metric == "value" and not a.get("target")
    wide = by in _TIME_BY and not code and bool(a.get("target")) and not any(a.get(k) is not None for k in ("stage", "at_least_pct", "below_pct", "compare_to"))  # 이름을 말한 곳의 흐름은 재는 물질을 나란히
    out: dict[str, Any] = {**scope, "items": [code] if code else (["nox"] if one and not wide else list(ALL_ITEMS)), "metric": metric, "agg": agg, **_when(a), "by": by or "stack", **_stage(a)}
    if by == "time" and out.get("period") in (None, "latest") and not _when(a).keys() - {"period"}:
        out["period"] = "h24"
    if wide:
        out["wide"] = True
    if a["metric"] in ("avg_ratio", "avg_value", "max_value", "latest_value"):  # 평균과 농도만으로는 초과가 보이지 않는다: 기준 대비 최고와 초과 칸 수를 늘 함께
        out["peaks"] = True
    if len(out["items"]) > 1 and out["by"] == "stack" and metric in ("ratio", "change") and _one_per_stack(a):  # 조건에 든 물질이 여럿이면 한 줄에 모두 적는다(compose hits)
        out["per_stack"] = True
    if a["metric"] == "latest_ratio" and not any(a.get(k) is not None for k in ("stage", "at_least_pct", "below_pct", "limit", "compare_to")):
        out["with_stages"] = True
    for k, to in (("at_least_pct", "at_least"), ("below_pct", "below"), ("sort", "sort"), ("limit", "top_n"), ("compare_to", "period_b")):
        if a.get(k) is not None:
            out[to] = a[k]
    return [("compose", out)]


_REPORT_KIND = {"yesterday": "daily", "today": "today", "week": "weekly", "month": "monthly", "last_month": "last_month"}


def inner_calls(name: str, raw: Any) -> list[tuple[str, dict[str, Any]]]:
    """모델 도구 호출 → [(기존 도구, 칸)]. 칸이 틀리면 BadCall. no_lookup은 조회가 없어 빈 목록(need_target만 대상을 묻는 폼)."""
    a = check(name, raw)
    pol = {"pollutant": a["item"]} if a.get("item") else {}
    if name == "no_lookup":
        return _ask_target(a) if a["reason"] == "need_target" else []
    if name == "data_status":
        return [("now_status", {**_scope(a), **pol})] if a.get("target") else _ask_target(a)
    if name == "data_query":
        return _data_query(a)
    if name == "data_info":
        if a.get("min_stacks") and a["about"] != "list":
            raise BadCall("min_stacks는 about=list에만 쓴다.")
        if a["about"] == "count":
            return [("place_counts", _scope(a))]
        if a["about"] == "list":
            named = {"scope": "sites_named", "name": a["target"]} if a.get("target") else _scope(a)
            return [("place_list", {**named, **({"min_stacks": a["min_stacks"]} if a.get("min_stacks") else {})})]
        if not a.get("target"):
            return _ask_target(a)
        if a["about"] == "first_data":
            return [("last_ok", {**_scope(a), **pol, "view": "first"})]
        return [("site_info", {"scope": "site_named", "name": a["target"]})]
    if name == "ai_prediction":
        view = a.get("view", "now")
        if a.get("target"):
            return [("decision_status", {**_scope(a), **pol, "view": "status" if view == "now" else view, **(_when(a) if view in ("history", "check") else {})})]
        if view != "now":
            return _ask_target(a)
        return [("forecast", {**_scope(a), **pol, "entry": True, **({"top_n": a["limit"]} if a.get("limit") else {})})]
    if name == "doc_search_law":
        return [("search_law", {"query": a["question"], **{k: a[k] for k in ("situation", "sanction", "ratio_pct") if a.get(k) is not None}})]
    if name == "service_guide":
        return [("explain", {"term": a["topic"]})]
    out = {**_scope(a), **({"pollutants": a["items"]} if a.get("items") else {})}  # make_report
    if not a.get("date_from"):
        out["kind"] = _REPORT_KIND[a.get("period", "yesterday")]
    elif a.get("date_to", a["date_from"]) == a["date_from"]:
        out.update(kind="date", date=a["date_from"])
    else:
        out.update(kind="range", date_from=a["date_from"], date_to=a["date_to"])
    return [("report", out)]
