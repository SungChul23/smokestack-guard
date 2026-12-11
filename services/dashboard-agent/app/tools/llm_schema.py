"""LLM이 보는 도구 목록(스키마). HANDLERS(모델에 여는 도구)에서 만들고, 칸 설명은 한곳에서 관리한다.

원칙
- LLM은 HANDLERS에 있는 카드만 도구로 본다(실행 못 하는 카드는 목록에 없다 = 서비스 범위 밖).
- 칸 허용 값은 도구 쪽 상수(core.PERIOD_IDS 등)와 같은 곳에서 가져와 어긋나지 않게 한다.
- `target`(후보를 골라 다시 보낼 때 시스템이 넣는 식별자)은 LLM에게 보이지 않는다.
- 기본값이 있는 칸은 비워 두면 기본값이 쓰인다. 모르는 값은 지어내지 말고 비운다.
- 도구 외 2개: search_law(법령 검색 요청: 검색어·물질만 만든다), request_form(폼으로 사용자에게 받기).
"""

from __future__ import annotations

import re
from typing import Any

from app.tools import catalog as _cat
from app.tools.core import PERIOD_IDS, WEEK_PERIODS
from app.tools.plan_call import FILTERABLE, HANDLERS

# 조회할 수 있는 물질 7종(자료가 있는 것은 nox·sox만, 나머지는 도구가 '준비 중'으로 돌려준다)
POLLUTANTS = ("nox", "sox", "dust", "hcl", "hf", "nh3", "co")

SCOPES = ("stack_named", "site_named", "sites_named", "favorites", "region", "national")  # 화면 선택(stack_selected·site_selected)은 모델이 쓰지 않는다(spec 325). 카드·이어 보기만 쓴다

# 도구별 기본값: 모델이 비워 두면 이 값이 쓰인다. 모델에게 보내는 도구 목록(프롬프트 캐시·평가 대상)의 일부라 손으로 둔다.
# 화면 카드의 기본값(app/catalog/cards.json)과 어긋나면 tests/test_catalog.py가 잡는다. 범위(scope)는 다르다: 카드는 '선택한 굴뚝'이 기본이지만 모델은 화면 선택을 보지 않는다.
DEFAULTS: dict[str, dict[str, Any]] = {
    "attention": {"scope": "national", "pollutant": "nox", "condition": "exceed", "threshold": 90, "period": "today"},
    "value": {"pollutant": "nox", "period": "latest", "measure": "last"},
    "rank": {"scope": "national", "pollutant": "nox", "period": "yesterday", "measure": "max", "direction": "high", "top_n": 5},
    "site_view": {"pollutant": "nox", "period": "yesterday", "measure": "mean"},
    "gaps": {"pollutant": "nox", "period": "yesterday"},
    "reception": {"scope": "national", "pollutant": "nox", "period": "today", "view": "missing"},
    "trend": {"pollutant": "nox", "period": "h24", "grain": "hour"},
    "last_ok": {"pollutant": "nox"},
    "hour_pattern": {"scope": "national", "pollutant": "nox", "period": "week"},
    "surge": {"scope": "national", "pollutant": "nox", "hours": 3},
    "margin": {"pollutant": "nox", "period": "latest"},
    "stack_summary": {"pollutant": "nox"},
    "forecast": {"scope": "national", "pollutant": "nox", "top_n": 10},
    "empty_cells": {"scope": "national", "pollutant": "nox", "period": "today", "focus": "empty"},
    "limit_status": {"scope": "national", "pollutant": "nox", "period": "today", "condition": "exceed", "threshold": 90},
}

_SCOPE_HELP = (
    "대상 범위. 사업장·굴뚝 이름을 말했으면(또는 직전 대화의 대상이면) stack_named/site_named + name, '내 사업장·즐겨찾기'면 favorites, "
    "지역이면 region + region, 대상을 한정하지 않았으면 national. 굴뚝 하나가 필요한데 이름도 직전 대상도 없으면 이름을 지어내지 말고 request_form을 부른다."
)

ARG_SPECS: dict[str, dict[str, Any]] = {
    "pollutants": {"type": "array", "items": {"type": "string", "enum": ["nox", "sox", "dust", "tsp", "hcl", "co", "nh3", "hf"]}, "maxItems": 2,
                   "description": "리포트 표·그래프에 넣을 물질 최대 2개(말했을 때만). 다른 물질은 요약과 CSV에 들어간다. dust=먼지(TSP)."},
    "show": {"type": "string", "enum": ["top5", "alerts", "rising"], "description": "화면 묶음: top5 우선 확인 상위 5곳, alerts 경고 목록·경고 배지 숫자, rising 상승 추세 알림."},
    "hours": {"type": "integer", "minimum": 1, "maximum": 24, "description": "최근 N시간(급등을 볼 창). 말하지 않았으면 비운다(기본 3, 최대 24)."},
    "scope": {"type": "string", "enum": list(SCOPES), "description": _SCOPE_HELP},
    "name": {"type": "string", "description": "사업장 또는 굴뚝 이름(scope가 *_named일 때). 사용자가 말했거나 대화에서 확실한 이름만. 번호는 '1번 굴뚝'처럼 함께 적어도 된다. 같은 번호가 겹치는 굴뚝은 '1-2번'처럼 '-'까지 그대로 적는다. '2번은?', '1-2번 오늘'처럼 번호만 말하면 직전 대상과 같은 사업장의 그 번호다(사업장 이름 + 번호)."},
    "region": {"type": "string", "description": "지역 이름(scope=region일 때). 예: 경기, 화성, 충북"},
    "pollutant": {"type": "string", "enum": list(POLLUTANTS), "description": "물질. nox 질소산화물, sox 황산화물, dust 먼지(TSP), hcl 염화수소, hf 불화수소, nh3 암모니아, co 일산화탄소. 말하지 않으면 비운다."},
    "period": {"type": "string", "enum": [*PERIOD_IDS, *WEEK_PERIODS], "description": "기간. latest 지금(최신), today 오늘 현재까지, yesterday 어제(날짜로 바꾸지 말고 yesterday), h24 최근 24시간, h72 최근 3일, week 지난 7일(일주일·4~7일), this_week 이번 주(월요일~지금), last_week 지난주(지난 월~일), month 이번 달, last_month 지난달, date 날짜 지정(date 칸 필요)."},
    "date": {"type": "string", "description": "period=date일 때의 날짜 YYYY-MM-DD. 사용자가 말한 날짜만 넣는다(연도를 말하지 않았으면 [현재 시각]의 연도). '그저께'·'지난주 화요일'·'3일 전'처럼 상대 날짜는 계산하지 말고 맥락의 [날짜표]에서 그 날을 골라 넣는다(표보다 먼 날은 표의 날짜에서 센다). 오늘·어제는 date가 아니라 period=today·yesterday."},
    "measure": {"type": "string", "enum": ["last", "mean", "max", "min"], "description": "집계: last 최신 값, mean 평균, max 최댓값, min 최솟값."},
    "direction": {"type": "string", "enum": ["high", "low"], "description": "high 높은 순, low 낮은 순."},
    "metric": {"type": "string", "enum": ["value", "ratio"], "description": "value 측정값 순, ratio 기준 대비 % 순."},
    "min_stacks": {"type": "integer", "minimum": 1, "maximum": 500, "description": "굴뚝이 N개 이상인 사업장만('굴뚝 5개 이상 사업장'). 사업장별로 묶고 굴뚝 많은 순."},
    "group_by": {"type": "string", "enum": ["status", "sido", "sigungu", "site", "stack", "reason"], "description": "묶는 기준: status 상태별 개수, sido 시도별, sigungu 시군구별, site 사업장별, stack 굴뚝별, reason 이유별."},
    "status": {"type": "string", "enum": ["stopped", "checking", "no_signal", "maintenance", "inspection", "not_monitored", "ambiguous", "other", "null_value"],
               "description": "상태 코드: stopped 가동중지, checking 확인중, no_signal 미수신, maintenance 보수중, inspection 점검중, not_monitored 미측정, null_value 상태는 정상인데 값이 비어 있음."},
    "focus": {"type": "string", "enum": ["empty", "stopped", "no_signal", "maintenance", "inspection", "checking", "not_monitored", "null_value", "no_row", "breaks"],
              "description": "줄 세울 이유. 사용자가 특정 이유를 말했을 때만: breaks 끊김(값이 들어오다 끊긴 횟수 — '끊긴·끊김이 잦은'), stopped 가동중지, no_signal 미수신, maintenance 보수, inspection 점검, checking 확인중, not_monitored 미측정, null_value 값 없음, no_row 수신 기록 없음. 말 안 했으면 비운다(빈 칸 많은 순, 표에는 모든 이유가 보인다)."},
    "look": {"type": "string", "enum": ["now", "any", "count", "duration", "new"],
             "description": "기준 대비 현황에서 볼 것: now 지금 넘은 곳(가장 최근 정상 값), any 기간 중 한 번이라도 넘은 곳, count 초과 횟수 많은 순, duration 오래 이어진 초과 순, new 새로 넘은 곳(밤사이 등, since와 함께). [비우면 기간이 지금이면 now, 아니면 any]"},
    "compare_by": {"type": "string", "enum": ["period", "target"], "description": "period 굴뚝 하나의 두 기간, target 두 굴뚝의 같은 기간."},
    "name_b": {"type": "string", "description": "비교할 두 번째 굴뚝 이름(compare_by=target)."},
    "since": {"type": "string", "enum": ["evening", "midnight", "h6"], "description": "밤사이 기준: evening 어제 저녁부터, midnight 자정부터, h6 최근 6시간."},
    "top_n": {"type": "integer", "minimum": 1, "maximum": 40, "description": "몇 곳. '하나만'·'가장 높은 곳 하나'는 1."},
    "condition": {"type": "string", "enum": ["exceed", "near"], "description": "exceed 허용기준 초과, near 기준에 가까움(threshold 이상, 초과 미만)."},
    "threshold": {"type": "number", "minimum": 50, "maximum": 100, "description": "condition=near일 때 기준 대비 몇 % 이상(기본 90)."},
    # 12-08: 낱말 보정(fixups) 대신 모델이 고른다. 등급은 core.GRADES(주의 70·경고 80·위험 90·초과 100, 측정값)
    "grade": {"type": "string", "enum": ["주의", "경고", "위험", "초과"], "description": "지금 측정값의 단계(등급)로 셀 때. '주의인 굴뚝'은 grade=주의(70~80), '주의 이상'은 or_above와 함께."},
    "or_above": {"type": "boolean", "description": "grade 단계 이상 전부(예: '경고 이상' = 경고·위험·초과)."},
    "still": {"type": "boolean", "description": "지금도 오르기 전의 1.5배 이상인 급등만(코드가 넣는 칸)."},
    "entry": {"type": "boolean", "description": "60분 안 위험 진입을 예측한 곳만, 물질을 합쳐 한 목록으로(코드가 넣는 칸)."},
    "at_least": {"type": "boolean", "description": "'N% 이상·넘은'처럼 숫자로 물을 때 threshold=N과 함께: 초과까지 포함해 센다."},
    "grain": {"type": "string", "enum": ["slot", "hour", "day"], "description": "추이 단위: slot 30분, hour 1시간, day 하루."},
    "view": {"type": "string", "enum": ["missing", "rate"], "description": "missing 값이 한 번도 안 들어온 굴뚝, rate 굴뚝별 수신률."},
    "query": {"type": "string", "description": "찾을 이름 또는 지역 일부."},
    "filter": {"type": "object", "description": "목록 결과 거르기(표 안 질문). 예: '그중 초과한 곳만'→ratio_min 100, '초과·근접만'→ratio_min 90, '80% 넘는 것만'→ratio_min 80, "
                                                "'수신률 50% 이하'→rate_max 50, '경기도만'→region 경기, '경기도 빼고'→region_not 경기, '자료 없음 빼고'→no_data exclude, '자료 없음인 곳만'→no_data only.",
               "properties": {"ratio_min": {"type": "number"}, "ratio_max": {"type": "number"}, "rate_min": {"type": "number"}, "rate_max": {"type": "number"},
                              "region": {"type": "string"}, "region_not": {"type": "string"}, "no_data": {"type": "string", "enum": ["exclude", "only"]}}},
    "date_from": {"type": "string", "description": "세세한 기간의 시작 날짜 YYYY-MM-DD([날짜표]에서). 사용자가 날짜 범위를 말했을 때만."},
    "date_to": {"type": "string", "description": "세세한 기간의 끝 날짜 YYYY-MM-DD(그날 포함). 사용자가 날짜 범위를 말했을 때만."},
    "time_from": {"type": "string", "description": "시작 시각 HH:MM(30분 단위). '오전만'·'밤 10시부터'처럼 시각을 말했을 때만."},
    "time_to": {"type": "string", "description": "끝 시각 HH:MM(포함하지 않음, 24:00 가능). 시각을 말했을 때만."},
}

# 도구별로 허용 값이 다른 칸
_ARG_OVERRIDES: dict[str, dict[str, dict[str, Any]]] = {
    # 조립 조회(12-09): 칸 이름이 다른 도구와 같아도 허용 값은 semantic.py 한 곳의 정의를 쓴다(순위 도구의 metric=value|ratio와 다르다)
    "compose": {"metric": {"type": "string", "enum": ["ratio", "value", "grade", "exceed", "empty", "change", "stacks"]},
                "agg": {"type": "string"}, "by": {}, "items": {"type": "array"}, "sort": {"type": "string", "enum": ["high", "low"]},
                "limit_scale": {"type": "number"}, "period_b": {"type": "string"}},
    "last_ok": {"view": {"type": "string", "enum": ["last", "first"], "description": "last 마지막 정상 수신(기본), first 자료가 언제부터 있나."}},
    "value": {"measure": {"type": "string", "enum": ["last", "mean", "max", "min", "median", "stddev", "ratio", "peak_time"], "description": "last 최신 값, mean 평균, max 최댓값, min 최솟값, median 중앙값, stddev 표준편차, ratio 기준 대비 %, peak_time 가장 높았던 시각. 지금이 아닌 기간(어제·오늘·이번 달 등)을 말하고 집계를 말하지 않았으면 mean을 넣는다."}},
    "rank": {"measure": {"type": "string", "enum": ["max", "mean", "min"], "description": "순위를 매길 집계. max 최댓값, mean 평균, min 최솟값."},
             "metric": {"type": "string", "enum": ["value", "ratio"], "description": "ratio 기준 대비 % 순(기본, '가장 높은·위험한 곳'), value 측정값(ppm) 크기 순. 'ppm·농도·측정값 크기'를 말할 때만 value. 비우면 ratio."}},
    "site_view": {"measure": {"type": "string", "enum": ["max", "mean", "min"], "description": "굴뚝별로 보여 줄 집계."}},
    "decision_status": {
        "view": {"type": "string", "enum": ["status", "cause", "history", "check"], "description": "status 판정 상태(단계·판정 이유·진입 확률), cause 판정 근거('왜 경고야': 판정 이유 + 모델이 본 근거 후보), history 지난 판정 흐름('언제부터 경고였어'·'몇 번'), check 예측과 그 뒤 실측('맞았어'·'왜 틀렸어'). [비우면 기본값 status]"},
        "pollutant": {**ARG_SPECS["pollutant"], "description": "물질(AI 판정은 nox·sox만 있다). 말하지 않으면 비운다(NOx·SOx 둘 다 보인다)."},
    },
    "forecast": {"top_n": {"type": "integer", "minimum": 1, "maximum": 30, "description": "몇 곳."}},
}

# 도구별로 고를 수 있는 scope가 want 묶음과 다른 것(판정 상태: 굴뚝 하나 또는 사업장 하나)
_SCOPES_BY_TOOL = {"decision_status": ["stack_named", "site_named"],
                   "now_status": ["stack_named", "site_named"],  # 굴뚝 이름으로 물은 뒤 후보를 골라도 실행된다(12-10)
                   "limit_status": ["stack_named", "site_named", "sites_named", "region", "national", "favorites"],  # 기준 대비 현황: 굴뚝 하나도 여러 곳도(12-06)
                   "empty_cells": ["stack_named", "site_named", "sites_named", "region", "national", "favorites"],  # 빈 칸 현황: 굴뚝 하나도 여러 곳도(12-06)
                   "site_view": ["site_named", "sites_named"],
                   "trend": ["stack_named", "site_named"],  # 굴뚝 하나, 또는 사업장 하나면 굴뚝별 추이(12-08 C-1)  # 여러 사업장 굴뚝들을 한 표로('모든 하이닉스 굴뚝들', 12-06 결정)
                   # 굴뚝 하나도 되는 범위 도구(12-05 측정: 굴뚝 이름에 사업장 범위를 줘서 사업장 굴뚝을 합침)
                   **{t: ["stack_named", "national", "region", "favorites", "site_named", "sites_named"] for t in ("hour_pattern", "excluded", "exceed_history", "surge")}}

# 카드가 요구하는 범위 종류(Handler.want)별로 고를 수 있는 scope 값
_SCOPES_BY_WANT = {
    "stack": ["stack_named", "site_named"],  # 사업장 이름만 말해도 된다(서버가 굴뚝을 찾고, 번호가 없으면 번호를 되묻는다)
    "site": ["site_named"],
    "any": ["national", "region", "favorites", "site_named", "sites_named"],  # sites_named: 이름이 맞는 사업장 전부('모든 하이닉스', 2026-12-05)
}

TOOL_DOCS: dict[str, str] = {
    "limit_status": "기준 대비 현황: 측정값(실측)이 허용기준을 넘은·가까운 것을 한 번에 본다 — 굴뚝마다 지금 비율, 기간 최대와 그 시각, 넘은 칸·초과 횟수·가장 긴 초과, 지금 이어지는 초과가 언제부터, 창 직전 비율. "
                    "'기준 넘은 곳·초과한 굴뚝·근접·90% 넘은·몇 번 넘었어·얼마나 오래 넘었어·밤사이 새로 넘은'은 모두 이 도구다(무엇을 볼지는 look, 근접은 condition=near+threshold). "
                    "주의·경고 같은 AI 단계나 곧 넘을 곳은 forecast, 개수만 묶어 세기(지역별·사업장별)는 signal.",
    "empty_cells": "빈 칸 현황: 값이 비는 칸(정상 값이 없는 칸)을 한 번에 본다 — 굴뚝마다 빈 칸 수·비율, 이유(가동중지·미수신·보수·점검·확인중·미측정·값 없음·수신 기록 없음), 기간 끝까지 이어진 빈 구간이 언제부터, 마지막 정상 값. "
                   "'끊김·끊긴·공백·결측·빈 칸·안 들어온·미수신·수신률·가동중지·점검·보수·값이 왜 비었어·언제부터 비었어·마지막으로 들어온 게 언제'는 모두 이 도구다. 굴뚝 하나(이름)면 빈 구간 목록도 함께. 특정 이유를 말했으면 focus만 채운다. '자주 끊긴·끊김이 잦은·들어오다 끊긴'은 focus=breaks(값이 있다가 없어진 횟수 순).",
    "site_info": "사업장 하나의 정보(지역·주소·굴뚝 수·굴뚝별 허용기준). '정보', '굴뚝이 몇 개야', '주소가 어디야'. 사업장의 측정값·상태('어때')는 site_view다.",
    "attention": "**측정값(실측)이** 허용기준을 넘었거나 기준의 N%에 가까운 굴뚝 목록(범위: 전국·지역·즐겨찾기·사업장). '초과한 굴뚝', '기준 넘은 곳', '기준 90% 넘은 곳'. 주의·경고·위험 같은 **단계 말**이나 '곧 넘을·위험해질' 같은 앞일은 forecast다. 기간: '지금·현재'면 period=latest, 시간 말이 없으면 비운다(오늘 중 한 번이라도). '기준의 N% 넘은·이상'은 초과한 곳도 포함하므로 condition=near(threshold=N)와 condition=exceed를 함께 부른다.",
    "value": "굴뚝 하나의 **숫자 하나**를 본다: 최신 값, 정한 기간(어제·오늘·이번 달·최근 24시간 등)의 평균·최댓값·최솟값, 기준 대비 %, 가장 높았던 시각. 질문에 기간 말이 있으면('이번 달 값', '오늘 값', '최근 3일 값') stack_summary가 아니라 이 도구에 그 기간을 넣는다.",
    "rank": "굴뚝 순위(높은 순·낮은 순, 몇 곳). 범위는 전국·지역·즐겨찾기·사업장.",
    "site_view": "사업장의 굴뚝 전부를 한 표로 나란히 본다(이름이 여러 사업장이면 scope=sites_named로 그 사업장들을 함께. '이 사업장 굴뚝 전부·목록·전체 굴뚝의 값', **'○○ 굴뚝들 비교'**). 사업장 이름만 있고 굴뚝을 둘로 정하지 않은 비교는 비교 카드(compare)가 아니라 이 도구다. 사업장 이름이 있으면 find가 아니라 이것을 쓴다. 굴뚝들의 **판정·단계**를 물으면 decision_status(scope=site_named)다.",
    "gaps": "**굴뚝 하나**의 값이 비어 있는(결측) 시간 구간과 그 원인 상태(점검·교정·미수신 등). '왜 값이 없어', '언제부터 비었어'. 여러 굴뚝 중 안 들어온 곳을 찾는 질문은 reception, 마지막으로 정상 값이 온 시각만은 last_ok, 상태 코드 뜻은 status_help다.",
    "reception": "수신 현황: **여러 굴뚝**(전국·지역·즐겨찾기·사업장) 중 값이 안 들어온 굴뚝 목록 또는 굴뚝별 수신률. '오늘 값이 안 들어온 굴뚝은?'처럼 굴뚝을 하나로 정하지 않은 질문은 이 도구다. '지금'이면 period=latest를 넣는다.",
    "trend": "굴뚝 하나(또는 사업장 하나면 굴뚝별)의 **지나간** 시간에 따른 흐름(추이·그래프·변화·시계열). '추이', '그래프', '흐름', '어떻게 변했어'일 때. 숫자 하나를 물으면 value. 앞으로 오를지·곧 넘을지는 forecast다.",
    "last_ok": "굴뚝 하나가 마지막으로 정상 값을 보낸 시각. view=first면 자료가 언제부터 있나(처음 들어온 시각).",
    "surge": "급등: 최근 N시간 안에 기준 대비 %가 30분 전·1시간 전보다 1.5배 이상 오른 굴뚝('급등', '갑자기 오른', '튄', '치솟은'). 그 칸이 기준의 70% 이하면 보지 않는다. 굴뚝 하나·사업장·지역·전국.",
    "hour_pattern": "시간대별 패턴: 기간 안 정상 값을 0~23시별로 평균('주로 몇 시에 높아', '시간대별 평균'). 굴뚝 하나·사업장·지역·전국.",
    "margin": "굴뚝 하나의 값이 허용기준까지 얼마나 여유가 있는지.",
    "stack_summary": "굴뚝 하나의 측정 상태를 한 장으로(현재값·오늘 최고·어제 평균·자료 상태). 기간 칸이 없다. 기간 말 없이 '상태 어때', '요약해줘', '괜찮아?'처럼 전반을 물을 때만 쓴다. 기간을 말했으면 value(숫자)나 trend(흐름)를 쓴다. '판정·단계·AI·경고야?'를 물으면 decision_status다.",
    "decision_status": "굴뚝 하나(또는 사업장 하나)의 **AI 판정**: 단계(정상·주의·경고·위험·초과·판단 보류), 판정 이유(규칙), 60분 안 진입 확률(모델 추정), 판정 기준 시각. '판정 어때', '무슨 단계야', '경고야 주의야', 'AI는 어떻게 봐' → view=status. '왜 경고야', '경고 원인', '판정 근거' → view=cause. 굴뚝 하나의 '1시간 뒤 예측·곧 넘을까'도 이 도구다(진입 확률). 여러 곳 목록은 forecast. 지난 판정 흐름('언제부터 경고였어'·'이번 달 몇 번')은 view=history, 예측이 맞았나('왜 틀렸어'·'넘는다더니 왜 정상')는 view=check(기간 칸). 경고가 났을 때 **해야 할 일·처분**은 search_law다.",
    "forecast": "범위(전국·지역·즐겨찾기·사업장) 안에서 **AI 판정** 단계가 높고 60분 안 기준 90% 진입 확률(모델 추정)이 높은 굴뚝 순위. '곧 넘을 곳', '위험해질 곳', '경고 단계인 곳', '주의 이상인 곳', '예측'. 지금 측정값이 이미 기준을 넘은 목록만 원하면 attention이다. 몇 ppm이 될지 같은 예측값은 회귀 모델이 있을 때만 함께 보인다. **60분 앞까지만** 본다: '내일·다음 주·오후에' 같은 더 먼 앞일은 이 도구를 부르지 말고 'AI 판정은 60분 앞까지만 본다'고 짧게 답한다. 모델 성능·정확도('AI 믿을 만해?')는 이 서비스에서 보지 않으니 부르지 말고 짧게 안내한다.",
    "find": "사용자가 사업장·굴뚝의 **이름·위치를 찾아 달라**(어디 있냐, 어떤 사업장이 있냐)고 할 때만 쓴다. 사업장 안의 굴뚝들을 보여 달라는 요청은 site_view다. 이름이 정해진 조회(값·추이·순위 등)는 이 도구 없이 해당 도구의 name 칸에 이름을 넣어 바로 부른다(이름 해석은 시스템이 한다).",
    "status_help": "측정 상태 코드(점검·교정·미수신 등)의 뜻을 설명한다('상태 코드 4가 뭐야'). 그 상태에서 해야 할 일·처분은 search_law다.",
}

# 칸이 비면 안 되는 것(기본값이 없는 칸). 나머지는 비워도 기본값이 쓰인다.
_REQUIRED: dict[str, list[str]] = {name: (["scope"] if h.want and "scope" not in DEFAULTS.get(name, {}) else []) for name, h in HANDLERS.items()}
_REQUIRED["find"] = ["query"]

LLM_ONLY_ARGS = {"target", "ids"}  # 시스템이 넣는 칸. LLM에게 보이지 않는다
CODE_ARGS = {"forecast": {"entry"}, "surge": {"grade", "or_above", "top_n", "still"}}  # 반복형 에이전트가 코드로 넣는 칸(12-10). 기본 경로의 도구 정의는 그대로 둔다

# 이어 보기(then): 목록 도구의 결과에서 N번째 굴뚝을 골라 굴뚝 하나 도구로 이어서 본다('제일 높은 곳의 추이').
# 모델 호출을 늘리지 않으려고 모델은 첫 응답에 then 칸만 채우고, 행을 고르고 대상을 넘기는 일은 코드가 한다(chat._run_then).
CHAIN_FROM = ("rank", "attention", "reception", "forecast", "limit_status", "empty_cells")
CHAIN_TO = ("value", "trend", "margin", "last_ok", "stack_summary", "decision_status")
THEN_SPEC: dict[str, Any] = {
    "type": "object",
    "description": (
        "목록 결과의 pick번째 굴뚝으로 이어서 볼 것. '제일 높은 곳의 추이', '1위 굴뚝 기준까지 여유', '초과한 곳 지금 값'처럼 "
        "목록을 봐야 대상이 정해지는 질문에만 넣는다(이름을 말한 굴뚝이면 넣지 않고 그 도구를 바로 부른다). 물질은 목록과 같다."
    ),
    "properties": {
        "tool": {"type": "string", "enum": list(CHAIN_TO), "description": "이어서 부를 굴뚝 하나 도구."},
        "pick": {"type": "integer", "minimum": 1, "maximum": 10, "description": "목록의 몇 번째 굴뚝(1위면 1). [비우면 기본값 1]"},
        "period": {"type": "string", "enum": [*PERIOD_IDS, *WEEK_PERIODS], "description": "이어서 볼 기간(비우면 그 도구의 기본값). week 지난 7일, this_week 이번 주, last_week 지난주."},
        "measure": {"type": "string", "enum": ["last", "mean", "max", "min", "median", "stddev", "ratio", "peak_time"], "description": "value일 때의 집계(비우면 기본값)."},
        "view": {"type": "string", "enum": ["status", "cause"], "description": "decision_status일 때: status 판정 상태, cause 판정 근거('1위 굴뚝 왜 경고야'). [비우면 기본값 status]"},
        "pollutant": {"type": "string", "enum": list(POLLUTANTS), "description": "이어서 볼 물질이 목록과 다를 때만('1위 굴뚝 SOx 추이'). [비우면 목록과 같다]"},
    },
    "required": ["tool"],
    "additionalProperties": False,
}


def _arg_spec(tool: str, arg: str) -> dict[str, Any]:
    return _ARG_OVERRIDES.get(tool, {}).get(arg) or ARG_SPECS[arg]


def build_tools() -> list[dict[str, Any]]:
    """Bedrock Converse toolSpec 목록."""
    tools: list[dict[str, Any]] = []
    for name, h in HANDLERS.items():
        props = {a: _arg_spec(name, a) for a in sorted(h.args - LLM_ONLY_ARGS - CODE_ARGS.get(name, set()))}
        if "scope" in props and (name in _SCOPES_BY_TOOL or h.want in _SCOPES_BY_WANT):
            props["scope"] = {**props["scope"], "enum": _SCOPES_BY_TOOL.get(name) or _SCOPES_BY_WANT[h.want]}
        for arg, dflt in DEFAULTS.get(name, {}).items():  # 기본값을 알려 줘야 묻지 않고 비워 둔다
            if arg in props:
                props[arg] = {**props[arg], "description": f"{props[arg]['description']} [비우면 기본값 {dflt}]"}
        if name in CHAIN_FROM:
            props["then"] = THEN_SPEC
        if name in FILTERABLE:  # 목록 거르기(2026-12-05, 실행기가 결과에 적용)
            props["filter"] = ARG_SPECS["filter"]
        schema: dict[str, Any] = {"type": "object", "properties": props, "additionalProperties": False}
        if _REQUIRED.get(name):
            schema["required"] = _REQUIRED[name]
        tools.append({"toolSpec": {"name": name, "description": TOOL_DOCS[name], "inputSchema": {"json": schema}}})
    tools.append({
        "toolSpec": {
            "name": "search_law",
            "description": "배출허용기준·처분·측정기기 관리·용어 정의·보고 기한 같은 법령·고시 근거를 찾는다. 측정기기 고장·값 안 들어옴·점검 중단·경고·초과·교체 같은 상황에서 '어떻게 해야 해·해도 돼·안 하면 어떻게 돼' 하고 해야 할 일과 받는 처분을 묻는 질문도 이 도구다. 검색어와 물질만 넘긴다(내용은 검색 결과로만 말한다).",
            "inputSchema": {"json": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "찾을 내용을 한국어 구로. 상황은 법령·고시 용어로 바꾼다(핵심 명사는 사용자 말 그대로 두고 처분·의무·기한·신고 같은 말을 더한다). 사용자가 말하지 않은 조항 번호·수치는 넣지 않는다. 예: 배출허용기준, 측정기기 고장 처분, 정도검사 주기"},
                    "pollutant": {"type": "string", "enum": list(POLLUTANTS), "description": "특정 물질에 관한 것일 때만."},
                    "docs": {"type": "array", "items": {"type": "string"}, "description": "[문서 목록]이 있으면 그 id 1~3개(답할 문서). 없으면 비운다."},
                },
                "required": ["query"],
                "additionalProperties": False,
            }},
        }
    })
    form_only = _cat.form_only_cards(_cat.load(), set(HANDLERS))
    only_doc = " · ".join(f"{c['id']}({c['title']}: {re.split(r'[(,·]', c.get('job', ''))[0].strip()[:30]})" for c in form_only)  # 줄여서(모델 부담)
    tools.append({
        "toolSpec": {
            "name": "request_form",
            "description": (
                "사용자에게 폼으로 직접 고르게 한다. 대상·기간 등 꼭 필요한 값을 알 수 없거나, 화면 선택과 직전 대화의 대상이 달라 '그 굴뚝'이 어느 쪽인지 정할 수 없을 때. "
                "값을 짐작해 채우지 않는다. 또 위 도구로는 없지만 카드로 되는 기능을 물으면 '준비 중'이라고 하지 말고 그 카드의 폼을 연다(card=카드 id, known=말한 값). compare는 굴뚝 하나의 두 기간 또는 굴뚝 두 개를 맞대는 비교이고, 한 사업장의 굴뚝 전체를 나란히 보는 '굴뚝들 비교'는 site_view다. "
                f"카드 전용: {only_doc}"
            ),
            "inputSchema": {"json": {
                "type": "object",
                "properties": {
                    "card": {"type": "string", "enum": sorted(set(HANDLERS) | {c["id"] for c in form_only}), "description": "열 카드(도구 이름 또는 카드 전용 카드 id)."},
                    "missing": {"type": "array", "items": {"type": "string"}, "description": "비어 있거나 정할 수 없는 칸 이름."},
                    "reason": {"type": "string", "description": "왜 물어야 하는지 한 줄(사용자에게 보이지 않아도 된다)."},
                    "known": {
                        "type": "object",
                        "description": "질문에서 사용자가 분명히 말한 칸 값(예: {\"pollutant\": \"sox\", \"period\": \"yesterday\"}, 비교 두 대상은 {\"name\": \"…\", \"name_b\": \"…\"}). 칸 이름은 반드시 도구 칸 이름(영문: name·name_b·pollutant·period·date·measure 등)으로 쓴다(한국어 칸 이름은 버려진다). 폼에 고정으로 보인다. 말하지 않은 칸·짐작한 값은 넣지 않는다.",
                    },
                },
                "required": ["card", "missing"],
                "additionalProperties": False,
            }},
        }
    })
    return tools


def effective_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """LLM이 넘긴 칸에 기본값을 덮어 실제로 실행될 칸을 만든다(평가·미리보기용)."""
    out = {k: v for k, v in (args or {}).items() if v not in (None, "")}
    for k, v in DEFAULTS.get(tool, {}).items():
        out.setdefault(k, v)
    return out


def filter_problems(v: Any) -> list[str]:
    """목록 거르기(filter) 칸의 문제(모델 호출 검사와 실행부가 같은 규칙을 쓴다, 12-08 검토)."""
    if not isinstance(v, dict):
        return ["filter는 객체여야 함"]
    inner = ARG_SPECS["filter"]["properties"]
    out = [f"filter.{x}는 없는 칸(허용: {', '.join(inner)})" for x in v if x not in inner]
    for x, xv in v.items():
        q = inner.get(x) or {}
        if "enum" in q and xv not in q["enum"]:
            out.append(f"filter.{x}={xv!r}은 허용 값이 아님(허용: {', '.join(map(str, q['enum']))})")
        elif q.get("type") == "number" and (isinstance(xv, bool) or not isinstance(xv, (int, float))):
            out.append(f"filter.{x}={xv!r}은 숫자가 아님")
    return out


def _then_problems(v: Any) -> list[str]:
    """이어 보기(then) 칸의 문제."""
    if not isinstance(v, dict):
        return ["객체가 아님"]
    props = THEN_SPEC["properties"]
    out = [f"받지 않는 칸: {k}" for k in v if k not in props]
    if v.get("tool") not in CHAIN_TO:
        out.append(f"tool={v.get('tool')!r}은 허용 값이 아님(허용: {', '.join(CHAIN_TO)})")
    for k in ("period", "measure", "view", "pollutant"):
        if k in v and v[k] not in props[k]["enum"]:
            out.append(f"{k}={v[k]!r}은 허용 값이 아님")
    if "pick" in v and (isinstance(v["pick"], bool) or not isinstance(v["pick"], int) or not 1 <= v["pick"] <= 10):
        out.append(f"pick={v['pick']!r}은 1~10의 정수가 아님")
    return out


def tool_schema(tool: str) -> dict[str, Any] | None:
    """도구의 입력 스키마. 모델 도구(build_tools)에 없으면 카드 전용 도구에서 만든다(오케스트레이션 Agent가 부른다, 2026-12-05):
    칸 이름과 아는 칸의 허용 값만 담는다."""
    if tool == "explain":  # 용어 설명(12-08, app/glossary.py): 모든 Agent가 부른다
        from app.glossary import TERMS

        return {"type": "object", "properties": {"term": {"type": "string", "enum": list(TERMS)}}, "required": ["term"], "additionalProperties": False}
    spec = next((t["toolSpec"] for t in build_tools() if t["toolSpec"]["name"] == tool), None)
    if spec is not None:
        return spec["inputSchema"]["json"]
    from app.tools.plan_call import CARD_ONLY

    h = CARD_ONLY.get(tool)
    if h is None:
        return None
    props = {a: dict(_ARG_OVERRIDES.get(tool, {}).get(a) or ARG_SPECS.get(a) or {}) for a in h.args if a not in LLM_ONLY_ARGS}
    if "scope" in props and (tool in _SCOPES_BY_TOOL or h.want in _SCOPES_BY_WANT):
        props["scope"]["enum"] = _SCOPES_BY_TOOL.get(tool) or _SCOPES_BY_WANT[h.want]
    if tool in FILTERABLE:
        props["filter"] = dict(ARG_SPECS["filter"])
    return {"type": "object", "properties": props}


def validate_call(tool: str, args: dict[str, Any]) -> list[str]:
    """스키마를 어긴 호출의 문제 목록(빈 목록이면 통과). 실행 전 검증에 쓴다."""
    schema = tool_schema(tool)
    if schema is None:
        return [f"없는 도구: {tool}"]
    spec = {"inputSchema": {"json": schema}}
    schema = spec["inputSchema"]["json"]
    props = schema["properties"]
    code_only = {"request_form": {"prefill"}, **CODE_ARGS}.get(tool, set())  # 코드만 넣는 칸(직전 대상 범위 기본값, 12-07). 모델 도구 설명에는 없다
    problems = [f"받지 않는 칸: {k}" for k in args if k not in props and k not in code_only]
    problems += [f"필수 칸 없음: {k}" for k in schema.get("required", []) if args.get(k) in (None, "")]
    for k, v in args.items():
        p = props.get(k)
        if k == "then" and p:
            problems += [f"then.{x}" for x in _then_problems(v)]
            continue
        if p and p.get("type") == "object" and p.get("properties"):  # 안쪽 칸도 정의대로(12-05: strict tool use는 칸 48개로 Bedrock 한도 24 초과라 코드로 같은 검사)
            if not isinstance(v, dict):
                problems.append(f"{k}는 객체여야 함")
                continue
            inner = p["properties"]
            problems += [f"{k}.{x}는 없는 칸(허용: {', '.join(inner)})" for x in v if x not in inner]
            for x, xv in v.items():
                q = inner.get(x) or {}
                if "enum" in q and xv not in q["enum"]:
                    problems.append(f"{k}.{x}={xv!r}은 허용 값이 아님(허용: {', '.join(map(str, q['enum']))})")
                elif q.get("type") == "number" and (isinstance(xv, bool) or not isinstance(xv, (int, float))):
                    problems.append(f"{k}.{x}={xv!r}은 숫자가 아님")
            continue
        if p and "enum" in p and v not in p["enum"]:
            problems.append(f"{k}={v!r}은 허용 값이 아님(허용: {', '.join(map(str, p['enum']))})")
        elif p and p.get("type") in ("integer", "number"):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                problems.append(f"{k}={v!r}은 숫자가 아님")
            elif ("minimum" in p and v < p["minimum"]) or ("maximum" in p and v > p["maximum"]):
                problems.append(f"{k}={v!r}은 허용 범위({p.get('minimum')}~{p.get('maximum')})를 벗어남")
    return problems
