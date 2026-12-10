"""반복형 에이전트의 도구 8개(12-10): 모델이 보는 이름·설명·칸과, 칸 검사 → 기존 조회로 옮기기.

- 설명은 무엇을 하는지, 언제 쓰는지, 언제 쓰지 않고 무엇을 대신 쓰는지, 한계, 예시를 적는다(Converse 도구 정의에는 예시 칸이 없어 설명에 넣는다).
- 틀린 답 하나를 막으려고 문장을 덧대지 않는다. 길이는 tests/test_loop_agent.py가 묶는다.
- 칸이 틀리면 조회하지 않고 이유(BadCall)를 모델에게 돌려준다. 모델이 고쳐서 다시 부른다.
- 모델은 SQL·시간 계산·단계 판정을 하지 않는다. 이름 → id, 기간 → 시각은 코드가 한다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.tools.core import ALL_ITEMS


class BadCall(ValueError):
    """칸이 맞지 않는다. 글은 모델이 읽는 이유."""


ITEMS = ["nox", "sox", "dust", "hcl", "co", "nh3", "hf"]
PERIODS = ["latest", "today", "yesterday", "h24", "h72", "week", "this_week", "last_week", "month", "last_month"]
STAGES = ["주의", "경고", "위험", "초과", "주의 이상", "경고 이상", "위험 이상"]
# 지표 → 조립 조회(compose)의 (무엇을, 어떻게 모아)
METRICS: dict[str, tuple[str, str]] = {
    "latest_ratio": ("ratio", "latest"), "avg_ratio": ("ratio", "mean"), "max_ratio": ("ratio", "max"), "lowest_ratio": ("ratio", "min"),
    "latest_value": ("value", "latest"), "avg_value": ("value", "mean"), "max_value": ("value", "max"),
    "exceed_count": ("exceed", "count"), "exceed_longest": ("exceed", "longest"), "exceed_new": ("exceed", "new"),
    "stage_count": ("grade", "count"), "missing_count": ("empty", "count"), "missing_rate": ("empty", "rate"), "missing_longest": ("empty", "longest"),
    "change": ("change", "between"), "surge": ("change", "rise"),
}
BY = ["stack", "site", "sido", "sigungu", "day", "hour_of_day", "time"]
_PLACE_BY = {"stack", "site", "sido", "sigungu"}
COMPARE = ["yesterday_same_time", "yesterday", "last_week", "last_month"]
GUIDE = ["stages", "ratio", "now_lag", "hold", "near", "status_codes", "exceed_vs_violation", "ai_prediction", "prediction_limits", "tms"]
NO_LOOKUP = ["ask_back", "greeting", "out_of_scope", "about_previous"]


def _s(desc: str, enum: list[str] | None = None, **more: Any) -> dict[str, Any]:
    return {"type": "string", "description": desc, **({"enum": enum} if enum else {}), **more}


_TARGET = _s("사업장이나 굴뚝 이름. 사용자가 말한 그대로 쓴다(예: '가나에너지 1번 굴뚝'). '거기'·'그 굴뚝'이면 앞 대화의 이름을 쓴다. id를 만들지 않는다.")
_REGION = _s("시·도나 시·군·구 이름(예: '경기도', '울산 남구'). target과 함께 쓰지 않는다.")
# 같은 칸의 긴 설명은 data_status·data_query에만 두고 다른 도구는 짧게 가리킨다(고정 글을 줄인다)
_TARGET2 = _s("사업장·굴뚝 이름. data_status의 target과 같다.")
_REGION2 = _s("시·도나 시·군·구 이름.")
_FAV = {"type": "boolean", "description": "사용자가 '내 즐겨찾기'를 말했을 때만 true."}
_ITEM = _s("측정 물질. dust는 먼지(TSP). 사용자가 말하지 않으면 비운다(재는 물질을 모두 본다).", ITEMS)
_ITEM2 = _s("예측 물질. 비우면 둘 다.", ["nox", "sox"])
_PERIOD = _s("기간. latest=가장 최근 30분 칸('지금'), h24·h72=최근 24·72시간, week=어제까지 7일, last_week=지난주 월~일, month=이번 달. "
             "날짜를 말하면 비우고 date_from을 쓴다.", PERIODS)
_FROM = _s("시작 날짜 YYYY-MM-DD. 하루면 이것만 쓴다.", format="date")
_TO = _s("끝 날짜(그날 포함) YYYY-MM-DD. 한 번에 최대 31일.", format="date")

# (이름, 설명, 칸, 꼭 있어야 하는 칸)
TOOLS: list[tuple[str, str, dict[str, Any], list[str]]] = [
    ("data_status",
     "사업장 하나 또는 굴뚝 하나의 지금 상태를 본다. 재는 물질마다 최신 값, 허용기준, 기준 대비 %, 단계, 측정 상태, 측정 시각을 돌려준다. "
     "'가나에너지 지금 어때?', '1번 굴뚝 NOx 값', '왜 값이 안 나와?'처럼 이름을 말하고 현재를 물을 때 쓴다. "
     "어제·지난주 같은 지난 기간이나 여러 곳·순위는 data_query를 쓴다. 최신 칸이 정상이 아니면 값 대신 상태와 마지막 정상 값이 온다. 이때 정상이라고 말하지 않는다. "
     '예: {"target":"가나에너지 1번 굴뚝","item":"nox"}',
     {"target": _TARGET, "item": _ITEM}, []),
    ("data_query",
     "실측 자료를 기간·장소·지표로 집계한다. 순위, 조건에 맞는 곳 찾기, 몇 곳인지 세기, 추이, 지역별 묶기, 두 시점 비교에 쓴다. "
     "target·region·favorites를 모두 비우면 전국이다. 장소를 말하지 않은 질문은 되묻지 말고 비워서 부른다. "
     "'지금 초과한 곳'은 metric=latest_ratio에 stage=초과, '어제 초과한 곳'은 metric=exceed_count다. '가장 높은 곳'은 ratio 지표로 본다(허용기준이 굴뚝마다 달라 농도로는 비교하지 않는다). "
     "한 곳의 현재 상태만 물으면 data_status를, 앞으로 넘을 곳은 ai_prediction을 쓴다. 두 장소 비교는 장소마다 한 번씩 부른다. "
     "표는 최대 40행이고 전체 개수는 counts에 따로 온다. 합계 배출량은 구할 수 없다.\n"
     '예: 지난주 경기도에서 초과가 많은 사업장 5곳 → {"region":"경기도","period":"last_week","metric":"exceed_count","by":"site","limit":5}\n'
     '예: 지금 경고 이상인 곳 → {"metric":"latest_ratio","stage":"경고 이상"}\n'
     '예: 가나에너지 1번 굴뚝 최근 3일 NOx 추이 → {"target":"가나에너지 1번 굴뚝","item":"nox","period":"h72","metric":"avg_ratio","by":"time"}',
     {"metric": _s("무엇을 구할지. *_ratio는 허용기준 대비 %, *_value는 농도. latest=기간의 마지막 값, avg=평균, max=최고, lowest=최저. "
                   "exceed_count=초과한 30분 칸 수, exceed_longest=가장 오래 이어진 초과, exceed_new=기간 안에 새로 넘은 곳. stage_count=지금 단계별 굴뚝 수. "
                   "missing_*=값이 빈 칸의 수·비율·가장 긴 구간. change=기간 처음과 끝의 차이, surge=최근 몇 시간 안의 급등.", list(METRICS)),
      "target": _TARGET, "region": _REGION, "favorites": _FAV, "item": _ITEM, "period": _PERIOD, "date_from": _FROM, "date_to": _TO,
      "time_from": _s("하루 중 시작 시각 HH:MM(30분 단위). 시각을 말했을 때만."), "time_to": _s("하루 중 끝 시각 HH:MM."),
      "by": _s("무엇별로 묶을지. 비우면 굴뚝별. time=시간 흐름(추이), day=날짜별, hour_of_day=0~23시 시간대별.", BY),
      "stage": _s("이 단계인 곳만. 문턱은 코드가 안다. ratio 지표에만 쓴다.", STAGES),
      "at_least_pct": {"type": "number", "description": "기준 대비 이 % 이상인 곳만. 사용자가 숫자를 말했을 때만, ratio 지표에만 쓴다."},
      "sort": _s("high=큰 값부터(기본), low=작은 값부터.", ["high", "low"]),
      "limit": {"type": "integer", "minimum": 1, "maximum": 40, "description": "앞에서 몇 개만 볼지. 개수를 말했을 때만."},
      "compare_to": _s("같은 조회를 이 시점과 견줘 차이를 함께 구한다. '어제보다'·'지난주보다'라고 말했을 때만.", COMPARE)},
     ["metric"]),
    ("data_info",
     "변하지 않는 기준 정보를 본다. 사업장의 주소, 굴뚝 목록, 굴뚝·물질별 허용기준, 지역의 사업장·굴뚝 수, 자료가 언제부터 있는지를 돌려준다. "
     "'허용기준이 얼마야?', '주소 알려줘', '경기도에 굴뚝 몇 개야?'에 쓴다. 측정값이나 초과 여부는 들어 있지 않으니 data_status나 data_query를 쓴다. "
     "법이 정한 배출허용기준 조문은 doc_search_law다. "
     '예: {"about":"site","target":"가나에너지"}',
     {"about": _s("site=사업장 하나의 주소·굴뚝·허용기준(target 필요), count=지역의 사업장·굴뚝 수(region을 비우면 전국), first_data=굴뚝 자료의 시작 시각(target 필요).", ["site", "count", "first_data"]),
      "target": _TARGET2, "region": _REGION2, "item": _ITEM}, ["about"]),
    ("ai_prediction",
     "AI 모델이 판정 시각부터 60분 안을 예측한 결과를 본다. 물질은 NOx와 SOx뿐이다. "
     "target을 쓰면 그곳의 최신 판정이고, 비우면 곧 위험해질 것으로 예측된 곳의 목록이다(장소를 모두 비우면 전국). "
     "'곧 넘을 것 같은 곳', 'AI는 어떻게 봐?', '예측 근거가 뭐야?', '예측이 맞았어?'에 쓴다. 이미 넘은 곳은 예측이 아니라 실측이니 data_query를 쓴다. "
     "다른 물질이나 60분보다 먼 앞날은 예측이 없다. 예측은 참고값이고 단계는 실측으로 정한다. "
     '예: {"region":"울산"} 또는 {"target":"가나에너지 1번 굴뚝","view":"cause"}',
     {"target": _TARGET2, "region": _REGION2, "favorites": _FAV, "item": _ITEM2,
      "view": _s("now=최신 판정(기본), cause=모델이 본 근거, history=판정이 바뀐 흐름, check=예측과 그 뒤 실측 비교. now가 아니면 target이 필요하다.", ["now", "cause", "history", "check"]),
      "period": _s("history·check에서 볼 기간. 비우면 오늘.", PERIODS[1:])}, []),
    ("doc_search_law",
     "대기환경보전법령과 굴뚝 자동측정기기 업무편람에서 근거를 찾아 요약과 출처를 돌려준다. "
     "신고 기한, 개선명령, 과태료, 측정기기 관리 의무, 초과했을 때 해야 할 일처럼 법이나 지침이 정한 것을 물을 때 쓴다. "
     "이 서비스의 말뜻(주의·경고 단계, 자료 지연)은 service_guide를, 실제 측정값은 data 도구를 쓴다. 찾은 근거에 없는 조문이나 금액은 말하지 않는다. "
     '예: {"question":"자동측정기기 고장 시 신고 기한"}',
     {"question": _s("찾을 내용을 한 문장으로. '그럼 과태료는?'처럼 줄인 말은 앞 대화의 주제를 넣어 풀어 쓴다.")}, ["question"]),
    ("service_guide",
     "이 서비스가 쓰는 말과 기준의 정확한 뜻을 돌려준다. 단계를 나누는 %, 기준 대비 % 계산, '지금'의 뜻과 자료 지연, 판단 보류, 측정 상태 코드, 초과와 위반의 차이, AI 예측의 뜻과 한계를 다룬다. "
     "'경고는 몇 %부터야?', '왜 자료가 늦어?', '미수신이 뭐야?'에 쓴다. 이런 기준을 기억으로 답하지 않는다. "
     "법이 정한 의무와 처분은 doc_search_law를, 어떤 굴뚝이 지금 그 단계인지는 data_query를 쓴다. "
     '예: {"topic":"stages"}',
     {"topic": _s("stages=주의·경고·위험·초과 기준, ratio=기준 대비 %, now_lag='지금'과 자료 지연, hold=판단 보류·값 없음, near=근접, status_codes=점검·미수신 등 상태 코드, "
                  "exceed_vs_violation=초과와 법적 위반, ai_prediction=AI 사전 예측의 뜻, prediction_limits=예측을 믿어도 되는지, tms=굴뚝 TMS란.", GUIDE)}, ["topic"]),
    ("make_report",
     "기간 운영 요약 리포트를 만든다. 수신률, 초과, 최고값, 빈 구간을 한 번에 정리하고 화면에서 PDF와 CSV로 받을 수 있다. "
     "'리포트 만들어줘', '어제 보고서', '지난달 요약 정리'처럼 문서를 달라고 할 때 쓴다. 숫자 하나나 목록만 물으면 data_query를 쓴다. "
     "장소를 모두 비우면 전국이다. 표에는 물질을 두 가지까지 넣고 나머지는 요약과 CSV에 들어간다. "
     '예: {"target":"가나에너지","period":"week"}',
     {"target": _TARGET2, "region": _REGION2, "favorites": _FAV,
      "period": _s("리포트 기간. week=어제까지 7일, month=이번 달. 비우면 어제. 날짜를 말하면 비우고 date_from을 쓴다.", ["yesterday", "today", "week", "month", "last_month"]),
      "date_from": _FROM, "date_to": _TO,
      "items": {"type": "array", "items": {"type": "string", "enum": ITEMS}, "maxItems": 2, "description": "표에 넣을 물질. 사용자가 물질을 골랐을 때만."}}, []),
    ("no_lookup",
     "조회 없이 답할 때만 쓴다. message가 사용자에게 그대로 보이고 대화 차례가 끝난다. "
     "인사, 이 서비스와 상관없는 질문, 앞 답을 다시 설명하거나 줄여 달라는 말, 무엇을 묻는지 정말 알 수 없을 때가 해당한다. "
     "측정값·순위·예측·법령·용어를 물으면 쓰지 않고 해당 도구를 부른다. 장소·물질·기간이 빠진 것은 되물을 이유가 아니다. 비워서 부르면 전국·전체·기본 기간으로 본다. "
     "앞 대화에 없는 숫자나 사실을 message에 쓰지 않는다. "
     '예: {"reason":"greeting","message":"안녕하세요. 어떤 굴뚝이 궁금하십니까?"}',
     {"reason": _s("ask_back=뜻을 알 수 없어 되물음, greeting=인사·감사, out_of_scope=볼 수 없는 것(배출량·합계·영상 포함), about_previous=앞 답에 대한 말.", NO_LOOKUP),
      "message": _s("사용자에게 보일 한국어 답. 되물을 때는 같은 질문을 반복하지 않고 고를 수 있는 예를 든다.")}, ["reason", "message"]),
]
_BY_NAME = {t[0]: t for t in TOOLS}


def tool_specs() -> list[dict[str, Any]]:
    return [{"toolSpec": {"name": n, "description": d, "inputSchema": {"json": {"type": "object", "properties": p, "required": req, "additionalProperties": False}}}}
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
    if lack := [k for k in req if k not in a]:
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
        if p.get("format") == "date":
            try:
                date.fromisoformat(v)
            except ValueError as e:
                raise BadCall(f"{k}는 YYYY-MM-DD로 쓴다.") from e
        if kind == "integer" and not p["minimum"] <= v <= p["maximum"]:
            raise BadCall(f"{k}는 {p['minimum']}~{p['maximum']}이다.")
        if kind == "array" and len(v) > p["maxItems"]:
            raise BadCall(f"{k}는 {p['maxItems']}개까지다.")
    if sum(k in a for k in ("target", "region", "favorites")) > 1:
        raise BadCall("target·region·favorites 중 하나만 쓴다.")
    if a.get("date_to") and not a.get("date_from"):
        raise BadCall("date_to를 쓰려면 date_from도 쓴다.")
    if a.get("period") and a.get("date_from"):
        raise BadCall("period와 date_from 중 하나만 쓴다.")
    return a


# ── 모델 칸 → 기존 조회 ────────────────────────────────
def _scope(a: dict[str, Any]) -> dict[str, Any]:
    from app.tools.plan_call import split_name_code

    if a.get("target"):
        return {"scope": "stack_named" if split_name_code(a["target"])[1] else "site_named", "name": a["target"]}
    if a.get("region"):
        return {"scope": "region", "region": a["region"]}
    return {"scope": "favorites" if a.get("favorites") else "national"}


def _when(a: dict[str, Any]) -> dict[str, Any]:
    return {k: a[k] for k in ("period", "date_from", "date_to", "time_from", "time_to") if k in a}


def _ask_target(a: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """대상이 꼭 있어야 하는데 비었다: 화면의 값 조회 폼이 대상을 받는다."""
    return [("value", {"scope": "stack_named", "name": "", "period": "latest", **({"pollutant": a["item"]} if a.get("item") else {})})]


def _data_query(a: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    metric, agg = METRICS[a["metric"]]
    by = a.get("by", "")
    ratio = a["metric"].endswith("_ratio") and metric == "ratio"
    if (a.get("stage") or a.get("at_least_pct") is not None) and not ratio:
        raise BadCall("stage·at_least_pct는 latest_ratio·avg_ratio·max_ratio·lowest_ratio에만 쓴다.")
    if a.get("stage") and (a.get("at_least_pct") is not None or agg == "min"):
        raise BadCall("stage는 at_least_pct나 lowest_ratio와 함께 쓰지 않는다.")
    if by in ("time", "day", "hour_of_day") and (agg in ("latest", "longest", "new", "between", "rise") or metric in ("empty", "grade")):
        raise BadCall(f"{a['metric']}은 by={by}로 묶을 수 없다. 시간으로 묶으려면 avg_ratio·max_ratio·lowest_ratio·avg_value·max_value·exceed_count를 쓴다.")
    if metric == "grade" and by == "stack":
        raise BadCall("stage_count의 by는 비우거나 site·sido·sigungu다. 굴뚝 목록은 latest_ratio에 stage를 쓴다.")
    if a.get("compare_to") and (by == "time" or metric == "grade" or agg == "rise"):
        raise BadCall("compare_to는 by=time·stage_count·surge와 함께 쓰지 않는다. 기간마다 한 번씩 부른다.")
    if a.get("time_from") or a.get("time_to"):
        if a.get("period") not in (None, "today", "yesterday"):
            raise BadCall("time_from·time_to는 today·yesterday나 date_from과 함께 쓴다.")
    scope = _scope(a)
    if agg == "rise":
        if _when(a).keys() - {"period"} or a.get("period") not in (None, "latest", "today", "h24") or by not in ("", "stack"):
            raise BadCall("surge는 최근 24시간 안의 굴뚝별 급등만 본다. 다른 기간의 변화는 metric=change를 쓴다.")
        items = [a["item"]] if a.get("item") else ["nox", "sox"]
        hours = {"hours": 24} if a.get("period") in ("today", "h24") else {}
        return [("surge", {**scope, "pollutant": i, **hours}) for i in items]
    # 물질을 말하지 않으면 모두. 여러 곳의 농도·시간 흐름은 물질을 섞을 수 없어 NOx로 본다(결과 제목에 물질이 나온다)
    one = by in ("time", "day", "hour_of_day") and metric != "exceed" or metric == "value" and not a.get("target")
    code = {"dust": "tsp"}.get(a.get("item", ""), a.get("item"))
    items = [code] if code else (["nox"] if one else list(ALL_ITEMS))
    if by == "time" and not code:
        items = ["nox"]
    out: dict[str, Any] = {**scope, "items": items, "metric": metric, "agg": agg, **_when(a)}
    if by or metric != "grade":
        out["by"] = by or "stack"
    if by != "time" and out.get("period") is None and "date_from" not in out and (agg == "latest" or metric == "grade") and not a.get("time_from"):
        out["period"] = "latest"
    if by == "time" and out.get("period") in (None, "latest") and "date_from" not in out and not a.get("time_from"):
        out["period"] = "h24"
    if a.get("stage"):
        word = a["stage"].split()
        out.update(grade=word[0], or_above=len(word) > 1)
    for k, to in (("at_least_pct", "at_least"), ("sort", "sort"), ("limit", "top_n"), ("compare_to", "period_b")):
        if a.get(k) is not None:
            out[to] = a[k]
    return [("compose", out)]


_REPORT_KIND = {"yesterday": "daily", "today": "today", "week": "weekly", "month": "monthly", "last_month": "last_month"}


def inner_calls(name: str, raw: Any) -> list[tuple[str, dict[str, Any]]]:
    """모델 도구 호출 → [(기존 도구, 칸)]. 칸이 틀리면 BadCall. no_lookup은 조회가 없어 빈 목록."""
    a = check(name, raw)
    pol = {"pollutant": a["item"]} if a.get("item") else {}
    if name == "no_lookup":
        return []
    if name == "data_status":
        return [("now_status", {**_scope(a), **pol})] if a.get("target") else _ask_target(a)
    if name == "data_query":
        return _data_query(a)
    if name == "data_info":
        if a["about"] == "count":
            return [("place_counts", _scope(a))]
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
        return [("forecast", {**_scope(a), "pollutant": i}) for i in ([a["item"]] if a.get("item") else ["nox", "sox"])]
    if name == "doc_search_law":
        return [("search_law", {"query": a["question"]})]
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
