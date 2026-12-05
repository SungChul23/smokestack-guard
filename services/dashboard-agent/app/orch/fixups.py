"""모델이 고른 호출을 질문과 대조해 코드로 바로잡는다(2026-12-04 운영 기록 147턴 분석).

모델(Haiku)은 '말 안 한 칸은 비운다'는 규칙대로 칸을 비우고, 없는 기능은 비슷한 도구로 메우고, 이름은 아는 대로 완성한다.
이 층은 그 결과를 질문의 말과 맞춰 본다. 모델을 다시 부르지 않는다(비용 0).

- 기간: '일주일·7일·4일 동안' → week(지난 7일). 3일 단위(h72)로 조용히 줄이지 않는다.
- 끊김·공백·가동중지·미수신 목록 → reception(수신률 낮은 순). 최댓값 순위로 대신하지 않는다.
- 지역 굴뚝 목록·현황(그 도구가 지역을 받지 않을 때) → 지역 순위(값) 또는 지역 수신률(목록).
- '비율' 순위 → 기준 대비 % 순(metric=ratio).
- 질문에 없는 사업장 이름(포스코 → ㈜포스코 포항제철소)은 질문에 있는 말로 줄여 후보를 고르게 한다.
- 법령 검색에 물질을 붙이는 것은 기준·농도를 물을 때만.
- 폼(request_form)의 known에 허용 값이 아닌 값(period=h96·'일주일')은 버린다.
돌려주는 notes는 답 끝에 '이렇게 봤습니다' 한 줄로 보인다(코드 문장).
"""

from __future__ import annotations

import re
from typing import Any

from app.tools.core import PERIOD_IDS, norm_name
from app.tools.llm_schema import ARG_SPECS

WEEK_IDS = (*PERIOD_IDS, "week")
_WEEK = re.compile(r"일주일|1\s*주일|한\s*주|(?<!지)지난\s*주(?!\s*(?:[월화수목금토일]요일|같은|그\s*요일))|(?:최근|지난)\s*7\s*일|7\s*일\s*(?:동안|간)")
_NDAYS = re.compile(r"(?:최근|지난)\s*(\d{1,2})\s*일|(\d{1,2})\s*일\s*(?:동안|간|치)")
GAP_WORDS = re.compile(r"끊[기긴김겨겼]|공백|안\s*들어|미수신|빈\s*(?:구간|칸)|수신\s*[률율이]?\s*(?:낮|나쁜|안\s*좋)")
# 상태 코드 말 → excluded(status). 값이 null인 칸도 상태와 엮어 센다(2026-12-05)
STATUS_WORDS = ((re.compile(r"가동\s*(?:중지|중단|정지)"), "stopped"), (re.compile(r"점검"), "inspection"), (re.compile(r"보수\s*중|보수"), "maintenance"),
                (re.compile(r"확인\s*중"), "checking"), (re.compile(r"미측정"), "not_monitored"), (re.compile(r"\bnull\b|널\s*값|값이?\s*(?:null|널)", re.I), "null_value"))
_GROUP_WORD = ((re.compile(r"사업장\s*(?:별|마다)"), "site"), (re.compile(r"(?:지역|시도)\s*(?:별|마다)"), "sido"), (re.compile(r"(?:시군구|시|군|구)\s*(?:별|마다)"), "sigungu"), (re.compile(r"굴뚝\s*(?:별|마다)"), "stack"))
_ALL_WORDS = re.compile(r"모든|전부|전체|다\s*(?:보여|알려|뽑)|리스트|목록|몇\s*(?:개|곳)|개수|현황|사업장\s*별|사업장마다")
_ALL_REGION = re.compile(r"(?:전국|모든|전체)\s*(?:의\s*)?(?:굴뚝|사업장)\s*(?:목록|리스트|현황|몇|다|전부)?|(?:지역|시도)\s*별")  # 전국 묶음(시도별)
_MULTI = re.compile(r"모든\s*(?!굴뚝)\S+|(?:사업장|공장)\s*(?:들\s*)?(?:전부|전체|모두|다)|전국\s*(?:에\s*있는\s*)?\S+\s*(?:사업장|공장)")
_STACKS_ALL = re.compile(r"굴뚝\s*(?:들\s*)?(?:전부|전체|모두|다)|모든\s*굴뚝")  # 한 사업장의 굴뚝 전부
# 상태 말이 '세기'일 때만 상태 칸 수로(뜻·법을 묻는 '점검이 뭐야'·'점검하면 처벌받아?'는 그대로)
_COUNT_CUE = re.compile(r"많[이은았]|가장|제일|몇\s*(?:번|칸|곳|시간)|순위|top|상위|어디|목록|리스트|칸\s*수|횟수|얼마나\s*(?:있|됐|많)|별로|별\s|별$", re.I)
_DEFINE = re.compile(r"뭐야|뭔지|뜻|의미|무슨|처벌|해야|며칠|되나|돼\?|어떻게\s*돼|규정|의무|신고")
_LIST_CUE = re.compile(r"top|TOP|상위|가장|많[이은]|자주|순위|순서|\d+\s*(?:개|곳)|목록|리스트|어디|어느\s*굴뚝|굴뚝들", re.I)
_RANK_CUE = re.compile(r"top|TOP|상위|가장|많[이은]|자주|순위|순서|\d+\s*(?:개|곳)", re.I)
_STATUS_WORDS = re.compile(r"배출|현황|수치|값|ppm|농도|높|낮")
_RATIO = re.compile(r"비율|기준\s*대비|퍼센트|%")
_LAW_POLL = re.compile(r"기준|허용|농도|ppm|한도|배출\s*허용")
POLLUTANT_WORDS = re.compile(r"nox|sox|no[xsk]?\b|so[xn]?\b|질소|황산|황산화|먼지|tsp|염화|불화|암모니아|일산화|hcl|hf|nh3|\bco\b|오염\s*물질", re.I)
_CORP = re.compile(r"㈜|\(주\)|주식회사|\(사업장\)")
def _region_tools() -> frozenset[str]:
    from app.tools.plan_call import TOOLS

    return frozenset(t for t, h in TOOLS.items() if h.want == "any")


REGION_TOOLS = _region_tools()  # 지역 범위를 받는 도구(도구 정의에서, 12-05 측정: 손으로 적은 목록에 hour_pattern이 빠졌다)
_PCT = re.compile(r"(\d{2,3})\s*%\s*(?:이상|넘|초과|근접)")
STATUS_LABEL = {"stopped": "가동중지", "inspection": "점검중", "maintenance": "보수중", "checking": "확인중", "not_monitored": "미측정", "null_value": "값 없음(null)"}


def status_of(question: str) -> str | None:
    return next((st for rx, st in STATUS_WORDS if rx.search(question)), None)


def group_of(question: str) -> str | None:
    return next((g for rx, g in _GROUP_WORD if rx.search(question)), None)


def week_of(question: str) -> tuple[str | None, str]:
    """질문의 기간 말 → (기간 id, 안내). 3일보다 긴 '최근 N일'은 지난 7일로 본다(쿼리는 week까지)."""
    if _WEEK.search(question):
        return "week", ""
    m = _NDAYS.search(question)
    if m:
        n = int(m.group(1) or m.group(2))
        if n == 1:
            return "h24", ""
        if n in (2, 3):
            return "h72", ("" if n == 3 else "2일 단위는 없어 최근 3일로 봤습니다.")
        if 4 <= n <= 13:
            return "week", f"{n}일 단위는 없어 지난 7일(어제까지)로 봤습니다."
    return None, ""


def _strip_region(r: str) -> str:
    r = r.strip()
    return re.sub(r"권$", "", r) if len(r) > 2 else r


def _short_name(name: str, question: str, context: set[str]) -> str:
    """질문·맥락에 없는 이름이면 질문에 있는 말로 줄인다(모델이 13곳 중 하나를 조용히 고르지 않게). 줄일 말이 없으면 그대로."""
    if not name or any(name in c for c in context):  # 맥락(직전 대상·본 표·대화 기억 줄)에 있는 이름은 모델이 지어낸 것이 아니다
        return name
    nq = norm_name(question)
    if norm_name(name) and norm_name(name) in nq:
        return name
    if any(norm_name(name).startswith(norm_name(c)) or norm_name(c).startswith(norm_name(name)) for c in context if norm_name(c)):
        return name
    code = re.search(r"(\d{1,3}(?:-\d{1,2})?)\s*(?:번|호)?\s*(?:굴뚝)?\s*$", name)
    body = _CORP.sub(" ", name[: code.start()] if code else name)
    words = [w for w in re.split(r"[\s·,]+", body) if len(w) >= 2 and w != "굴뚝"]
    qwords = [w for w in re.split(r"[\s·,?!.]+", _CORP.sub(" ", question)) if len(w) >= 2]
    hit: list[str] = []
    whole = 0  # 이름의 말이 질문에 통째로 있는 수
    for w in words:
        if w in question:
            hit.append(w)
            whole += 1
            continue
        part = next((q for q in qwords if len(q) >= 2 and re.sub(r"[은는이가을를도의에]$", "", q) and re.sub(r"[은는이가을를도의에]$", "", q) in w), None)
        if part:
            hit.append(re.sub(r"[은는이가을를도의에]$", "", part))
    if not hit or whole == len(words):  # 이름의 말이 모두 질문에 통째로 있다(㈜·굴뚝 표기만 다름): 지어낸 것이 아니다
        return name
    out = " ".join(dict.fromkeys(hit))
    if code and code.group(1) in question:
        out += f" {code.group(1)}번 굴뚝"
    return out


def _known_ok(known: Any) -> dict:
    """폼 known의 허용 값이 아닌 값을 버린다(화면 카드가 버리고 화면 선택으로 채우던 원인)."""
    if not isinstance(known, dict):
        return {}
    out = {}
    for k, v in known.items():
        enum = list(WEEK_IDS) if k == "period" else ((ARG_SPECS.get(k) or {}).get("enum") if k == "pollutant" else None)  # 보기·집계는 카드마다 값이 달라 그대로
        if enum and v not in enum:
            continue
        out[k] = v
    return out


def fix_calls(question: str, calls: list[dict[str, Any]], context: set[str] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """(바로잡은 호출, 안내). 호출 dict 모양은 {'tool','args', ...}를 유지한다(id 등 다른 키는 그대로)."""
    context = context or set()
    notes: list[str] = []
    per, per_note = week_of(question)
    gap = bool(GAP_WORDS.search(question))
    out = []
    status = status_of(question)
    grp = group_of(question)
    for c in calls:
        tool, a = c["tool"], dict(c.get("args") or {})
        form = tool == "request_form"
        card = str(a.get("card") or "") if form else tool
        base = _known_ok(a.get("known")) if form else dict(a)  # 칸 값(폼이면 known)
        if per:
            base["period"] = per
        region = _strip_region(str(base.get("region") or "")) if base.get("region") else ""
        name = str(base.get("name") or base.get("query") or "")
        one_stack = bool(name and re.search(r"\d", name))
        if (status and card not in ("excluded", "status_help", "search_law") and _COUNT_CUE.search(question) and not _DEFINE.search(question)
                and not one_stack):
            tool, a = "excluded", _scoped(base, region, name, question, {"status": status, "group_by": grp or "stack"})
            notes.append(f"'{STATUS_LABEL[status]}' 칸이 많은 순으로 봤습니다(상태 코드로 센 칸).")
        elif gap and _LIST_CUE.search(question) and not one_stack and card in ("gaps", "rank", "reception", "attention", "last_ok", "find"):
            tool, a = "reception", _reception_args(base, region, question)
            notes.append("값이 자주 끊긴 곳은 수신률이 낮은 순으로 봤습니다.")
        elif region and not name and (card not in REGION_TOOLS or (_ALL_WORDS.search(question) and not _RANK_CUE.search(question) and card != "signal")):
            tool, a = "signal", _scoped(base, region, "", question, {"group_by": grp if grp == "site" else "sigungu"})  # 지역 안은 시군구(지역별·시도별이라 해도)
        elif not region and not name and card in ("request_form", "site_view", "find", "region_compare", "reception", "attention") and _ALL_REGION.search(question):
            tool, a = "signal", _scoped(base, "", "", question, {"group_by": "site" if grp == "site" else ("sigungu" if grp == "sigungu" else "sido")})
        elif name and not one_stack and _MULTI.search(question) and not _STACKS_ALL.search(question) and card in ("site_view", "find", "site_info", "site", "signal", "stack_summary"):
            tool, a = "signal", {"scope": "sites_named", "name": _short_name(name, question, context), "group_by": "site", **{k: base[k] for k in ("pollutant", "period") if base.get(k)}}
        elif card == "signal" and _PCT.search(question) and not _ALL_WORDS.search(question):
            n = int(_PCT.search(question).group(1))
            tool, a = "attention", {k: v for k, v in base.items() if k not in ("group_by",)}
            a.update(condition="near", threshold=min(max(n, 50), 100))
            notes.append(f"기준 {n}% 넘은 곳은 근접 목록으로 봤습니다(초과한 곳은 '초과한 곳'으로 물어봐 주십시오).")
        elif form:
            a["known"] = base
        else:
            a = base
            if a.get("region"):
                a["region"] = region
            if tool == "rank" and _RATIO.search(question) and a.get("metric") != "ratio":
                a["metric"] = "ratio"
            if tool == "search_law" and a.get("pollutant") and not _LAW_POLL.search(question):
                a.pop("pollutant")
            if a.get("name"):
                short = _short_name(str(a["name"]), question, context)
                if short != a["name"]:
                    a["name"] = short
                    if a.get("scope") == "stack_named" and not re.search(r"\d", short):
                        a["scope"] = "site_named"
            if a.get("scope") == "site_named" and _MULTI.search(question) and not _STACKS_ALL.search(question) and tool in REGION_TOOLS:
                a["scope"] = "sites_named"
        if tool != "request_form" and "period" in a and "period" not in _slots(tool):
            a.pop("period")
        out.append({**c, "tool": tool, "args": a})
    if per_note and any("period" in (x["args"] or {}) for x in out):
        notes.insert(0, per_note)
    return out, list(dict.fromkeys(notes))


def _slots(tool: str) -> set[str]:
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(tool)
    return set(h.args) if h else set()


def _scoped(base: dict, region: str, name: str, question: str, extra: dict) -> dict:
    """범위 칸: 지역 > 이름(여러 곳이면 sites_named) > 전국. 물질·기간은 그대로."""
    out = dict(extra)
    if region:
        out.update(scope="region", region=region)
    elif name:
        out.update(scope="sites_named" if _MULTI.search(question) else (base.get("scope") if base.get("scope") in ("site_named", "stack_named", "sites_named") else "site_named"), name=name)
    elif base.get("scope") == "favorites":
        out["scope"] = "favorites"
    else:
        out["scope"] = "national"
    for k in ("pollutant", "period"):
        if base.get(k):
            out[k] = base[k]
    return out


def _reception_args(a: dict, region: str, question: str) -> dict:
    out = {"view": "rate" if _RANK_CUE.search(question) else "missing"}
    if region:
        out.update(scope="region", region=region)
    elif a.get("scope") in ("site_named", "favorites") or a.get("name"):
        out.update(scope=a.get("scope") or "site_named", **({"name": a["name"]} if a.get("name") else {}))
    else:
        out["scope"] = "national"
    for k in ("pollutant", "period"):
        if a.get(k):
            out[k] = a[k]
    return out


_PERIOD_WORDS = re.compile(r"지금|현재|최근|최신|오늘|어제|그제|그저께|이번|지난|일주일|주간|\d+\s*(?:일|시간|주|월)|하루|이틀|사흘|달|월\b|\d{1,2}\s*[./-]\s*\d{1,2}|날짜")
_PERIOD_LABEL = {"latest": "지금(가장 최근 값)", "today": "오늘 현재까지", "yesterday": "어제 하루", "h24": "최근 24시간", "h72": "최근 3일",
                 "week": "지난 7일", "month": "이번 달", "last_month": "지난달"}
_NO_NOTE_TOOLS = ("find", "site_info", "status_help", "search_law")


def assumed_note(question: str, plans: list[dict[str, Any]], notes: list[str]) -> str:
    """답 끝 한 줄: 질문에 없던 값(물질·기간)을 무엇으로 봤는지 + 코드가 바꾼 것. 없으면 빈 글.
    판정(decision_status)은 물질을 비우면 NOx·SOx를 함께 보이므로 물질을 적지 않는다."""
    from app.tools.core import ITEM_LABEL
    from app.tools.llm_schema import DEFAULTS
    from app.tools.plan_call import HANDLERS

    said_poll = bool(POLLUTANT_WORDS.search(question))
    said_per = bool(_PERIOD_WORDS.search(question))
    polls: list[str] = []
    pers: list[str] = []
    for p in plans:
        tool, args = str(p.get("tool") or ""), dict(p.get("args") or {})
        h = HANDLERS.get(tool)
        if not h or tool in _NO_NOTE_TOOLS:
            continue
        dflt = DEFAULTS.get(tool, {})
        if not said_poll and "pollutant" in h.args and not (tool == "decision_status" and not args.get("pollutant")):
            lab = ITEM_LABEL.get(str(args.get("pollutant") or dflt.get("pollutant") or "nox"))
            if lab and lab not in polls:
                polls.append(lab)
        if not said_per and "period" in h.args:
            lab = _PERIOD_LABEL.get(str(args.get("period") or dflt.get("period") or ""))
            if lab and lab not in pers:
                pers.append(lab)
    parts = ([f"물질 {'·'.join(polls)}"] if polls else []) + ([f"기간 {'·'.join(pers)}"] if pers else [])
    lines = list(notes)
    if parts:
        other = "SOx" if polls == ["NOx"] else "NOx"
        lines.append(f"질문에 없던 값은 {' · '.join(parts)}로 봤습니다. 다르게 보려면 '{other}로', '지난 7일로'처럼 이어서 물어봐 주십시오.")
    return " ".join(lines)
