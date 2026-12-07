"""모델이 고른 호출의 칸 정합성을 코드로 맞춘다(2026-12-05 재설계).

원칙(11-18 '정규식 관문'과 같은 방향): 질문의 뜻은 모델이 읽는다. 여기서는 질문 문구를 정규식으로 읽어 모델의 판단(도구·보기)을
덮어쓰지 않는다. 문구 규칙은 표현마다 늘어나고 서로 부딪혔다(12-05: '점검이 뭐야'가 상태 칸 세기로, '그중 100% 넘는 것만'이 근접 목록으로).
뜻을 모델에게 알려 주는 일은 도구 설명의 예시(app/orch/prompts.py)가, 모델이 빠뜨린 것을 찾는 일은 칸 덮기 검사(app/orch/coverage.py)가 한다.

여기 남는 것은 말과 상관없는 칸 정합성과 정해진 정책뿐이다.
- 칸 정합성: 지역이 있는데 범위가 전국 → 지역 범위, 이름에 굴뚝 번호가 있는데 범위가 사업장 → 굴뚝 범위(그 도구가 받으면),
  이름 자리에 숫자만('1') + 질문에 'N위' + 직전 답이 목록 → 직전 목록 + 이어 보기, 질문·맥락에 없는 사업장 이름 → 질문의 말로 줄여 후보,
  그 도구에 없는 기간 칸 버리기, 폼 known의 허용 값이 아닌 기간·물질 버리기, 지역 이름 끝 '권' 떼기.
- 기간은 모델이 고른 대로 둔다(12-05: 질문 문구로 덮어쓰던 규칙 제거). 허용 값이 아닌 기간만 버린다.
- 직전 답의 기준 문장(basis_text: 모델이 last_basis를 부르면).
"""

from __future__ import annotations

import re
from typing import Any

from app.tools.core import PERIOD_IDS, WEEK_PERIODS, norm_name
from app.tools.llm_schema import ARG_SPECS

WEEK_IDS = (*PERIOD_IDS, *WEEK_PERIODS)
_CORP = re.compile(r"㈜|\(주\)|주식회사|\(사업장\)")
_STACK_CODE = re.compile(r"\d{1,3}(?:-\d{1,2})?\s*(?:번|호기?)\s*(?:굴뚝)?|굴뚝\s*\d{1,3}(?!\d|\s*(?:개|곳|기|대|군데))")  # '굴뚝 5개'는 개수(12-07)


# 이름 끝에 하이픈으로 붙인 굴뚝 번호('가나에너지-1'·'포스코-15-2'). 실제 사업장 이름 910곳에 '-숫자'로 끝나는 이름은 없다(12-07 확인)
_NOW_STAGE = re.compile(r"(?:지금|현재|최신)[^?]*?(주의|경고|위험)\s*(?:단계)?\s*(이상|인|에\s*해당)")  # '주의 이상' = 70~, '주의인' = 70~80(12-07)
_STAGE_PCT = {"주의": 70, "경고": 80, "위험": 90}
_AHEAD = re.compile(r"곧|예측|예상|앞으로|넘을|될\s*(?:것|까)|위험해질")  # '1시간 뒤'는 넣지 않는다(12-07 결정: 자료가 늦어 실시간으로 맞출 수 없는 애매한 말)
_AT_LEAST_PCT = re.compile(r"(\d{2,3})\s*%\s*\)?\s*(?:이상|넘|초과|보다\s*높)")
_DASH_CODE = re.compile(r"(?<=[가-힣)\]])\s*-\s*(\d{1,3}(?:-\d{1,2})?)\s*$")
# 직전 답을 이어 받는 꼴('그럼 …'·'어제는?'·'SOx로 바꿔'). route.FOLLOW는 '지금·어제'로 시작하기만 해도 걸려 여기서는 쓰지 않는다
_CONTINUES = re.compile(r"^\s*(?:그럼|그러면|그건|그거|그게|그중|그\s*중|이\s*중|거기서|여기서|방금|아까|다시)|[은는도]\s*요?\s*[?？]?\s*$|(?:으로|로)\s*(?:바꿔|바꾸|변경|다시)")
# 질문이 대상을 가리키는 말('이 사업장'·'거기'·'그 공장')
_REFER = re.compile(r"(?:이|그|저|해당|같은)\s*(?:사업장|굴뚝|곳|공장|회사|데)|여기|거기|저기|이곳|그곳")


def _carried_name(tool: str, a: dict, question: str, context: set[str]) -> bool:
    """범위 도구(목록·개수·순위)에 모델이 넣은 이름이 질문에는 없고 맥락(직전 대상 등)에서만 왔나.
    12-07 운영: '지금 초과된 굴뚝이 몇개 있어?'를 직전 대상(㈜천일에너지)으로 좁혀 답함(사용자는 전국을 물음).
    프롬프트의 '대상: 질문 속 이름 > [직전 대상]'은 굴뚝 하나를 묻는 도구의 규칙이다. 가리키는 말이나 이어 묻는 말('어제는?')이면 이어 받는다."""
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(tool)
    if not h or h.want != "any" or a.get("scope") not in ("site_named", "stack_named", "sites_named"):
        return False
    name = str(a["name"])
    if not any(name in c for c in context):  # 맥락에 없는 이름은 질문에서 왔거나 지어낸 것(_short_name이 다룬다)
        return False
    if _REFER.search(question) or _CONTINUES.search(question):
        return False
    q = norm_name(question)
    parts = [norm_name(p) for p in re.split(r"\s+", _CORP.sub(" ", name)) if len(norm_name(p)) >= 2]
    return not any(p in q or q in p for p in parts if p)  # 질문에 이름 조각이 하나도 없다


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


def _slots(tool: str) -> set[str]:
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(tool)
    return set(h.args) if h else set()


_ONE_TARGET = {"stack_named", "site_named", "stack_selected", "site_selected"}


def _scope_enum(tool: str) -> list | None:
    from app.tools.llm_schema import tool_schema

    return ((tool_schema(tool) or {}).get("properties", {}).get("scope") or {}).get("enum")


def _scope_ok(tool: str, scope: str) -> bool:
    enum = _scope_enum(tool)
    return not enum or scope in enum


def fix_calls(question: str, calls: list[dict[str, Any]], context: set[str] | None = None, prev: dict | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """(정합성을 맞춘 호출, 안내). 질문 문구로 도구와 모델이 고른 값을 바꾸지 않는다(12-05: 도구 바꾸기·목록 다시 감싸기·폼→도구는 없앴다).
    예외는 그 도구가 받을 수 없는 범위뿐이다(12-07): forecast에 굴뚝 하나 → 판정 상태(decision_status), 굴뚝·사업장 하나를 받는 도구에 지역·범위 없음 → 이름이 있으면 이름 범위, 없으면 폼,
    전국 → 미지원(cannot: 대상을 묻는 게 아니라 그 도구로 여러 굴뚝을 볼 수 없다).
    맞추는 것: 칸끼리의 정합성(지역이 있으면 범위=지역, 굴뚝 번호가 있으면 굴뚝 범위, 받지 않는 기간 칸 빼기)과
    질문·맥락에 없는 이름(모델이 여러 곳 중 하나를 지어 고른 것)을 사용자 말로 줄이기. 허용 값이 아닌 값은 형식 검사가 다시 고르게 한다."""
    context = context or set()
    out = []
    for c in calls:
        tool, a = c["tool"], dict(c.get("args") or {})
        if tool == "request_form":
            known = _known_ok(a.get("known"))
            if known.get("region"):
                known["region"] = _strip_region(str(known["region"]))
            a["known"] = known
            out.append({**c, "args": a})
            continue
        if tool == "forecast" and a.get("scope") in ("stack_named", "stack_selected"):  # 굴뚝 하나의 '1시간 뒤 넘을까'는 판정 상태다(도구 설명과 같은 약속, 12-07 감중: forecast가 굴뚝 범위를 받지 않아 사과)
            tool, a = "decision_status", {k: v for k, v in a.items() if k in ("scope", "name", "target", "pollutant")}
        pct = _AT_LEAST_PCT.search(question or "")
        stage = _NOW_STAGE.search(question or "") if not _AHEAD.search(question or "") else None
        if tool in ("forecast", "decision_status") and (pct or stage) and not (a.get("name") or a.get("target")):
            # 'N% 이상 몇 곳'·'지금 경고 단계 이상'은 지금 측정값의 기준 대비 개수다(12-07: 의도는 ML 예측이 아니라 지금 값.
            # 측정: '지금 경고 단계(80%) 이상 전국 몇 곳' → forecast '주의 이상 100곳·확률 50% 이상 19곳'). 단계 문턱은 rules.json v1(주의 70·경고 80·위험 90).
            # '곧·예측·넘을' 같은 앞일 말이 있으면 AI 판정 목록 그대로
            n = min(max(int(pct.group(1)), 50), 100) if pct else _STAGE_PCT[stage.group(1)]
            keep = {k: v for k, v in a.items() if k in ("scope", "region", "pollutant")}
            if stage is not None and not pct:  # 등급(core.GRADES): '주의인' = 주의 등급만(70~80), '주의 이상' = 주의 등급 이상(70~)
                cond = {"condition": "near", "threshold": n, "grade": stage.group(1), "or_above": stage.group(2) == "이상"}
            else:  # 숫자 %: 그 % 이상 전부(초과 포함)
                cond = {"condition": "exceed"} if n >= 100 else {"condition": "near", "threshold": n, "at_least": True}
            tool, a = "limit_status", {**keep, "look": "now", "period": "latest", **cond}
        if tool == "decision_status" and not (a.get("name") or a.get("target")) and a.get("scope") in (None, "", "stack_named", "site_named", "stack_selected", "site_selected"):
            # 대상 없는 판정 = 여러 곳 목록(12-07 측정: '곧 넘을 것 같은 굴뚝 top 5' → decision_status 굴뚝 이름 폼). 같은 뜻의 다른 질문은 forecast 전국으로 갔다
            tool, a = "forecast", {k: v for k, v in a.items() if k in ("pollutant", "top_n")} | {"scope": "national"}
        if tool == "decision_status" and a.get("scope") in ("national", "region", "favorites", "sites_named"):  # 여러 곳의 판정(12-07 재시험: '경고 단계 이상 전국 몇 곳' → 사과)
            tool, a = "forecast", {k: v for k, v in a.items() if k in ("scope", "region", "name", "pollutant")}
        if tool == "site_view" and a.get("scope") == "favorites":  # 즐겨찾기 사업장 상태(12-07 측정: site_view는 즐겨찾기를 받지 않아 사과)
            tool, a = "signal", {"scope": "favorites", "group_by": "site", **{k: v for k, v in a.items() if k in ("pollutant", "period", "date")}}
        if tool == "site_view" and a.get("region") and not a.get("name"):  # 지역의 사업장 목록('경기 사업장 나열해줘', 12-07 측정: site_view는 지역을 받지 않아 사과)
            tool, a = "signal", {"scope": "region", "region": a["region"], "group_by": "site", **{k: v for k, v in a.items() if k in ("pollutant", "period", "date")}}
        if a.get("name") and _DASH_CODE.search(str(a["name"])):  # '가나에너지-1' → '가나에너지 1번'(12-07 측정: 모델이 굴뚝 번호를 하이픈으로 붙임)
            a["name"] = _DASH_CODE.sub(lambda m: f" {m.group(1)}번", str(a["name"]))
            if a.get("scope") == "site_named":
                a["scope"] = "stack_named"
        enum = _scope_enum(tool)
        if (enum and set(enum) <= _ONE_TARGET and a.get("scope") not in enum and not a.get("target")
                and not (a.get("scope") == "stack_selected" and "stack_named" in enum)):  # 굴뚝·사업장 하나를 받는 도구에 지역·전국·범위 없음(12-07 감중: '[하동군 시설] 12시 NOx'가 사과)
            from app.orch.prompts import FORM_CARDS

            if a.get("name"):  # 이름이 있으면 이름 범위(후보는 plan_call이 묻는다)
                a["scope"] = "stack_named" if "stack_named" in enum else enum[0]
            elif a.get("scope") == "national":  # 전국을 굴뚝 하나용 도구로: 여러 굴뚝을 그 도구로 보는 기능이 없다(12-07 운영: '최근 3시간 급등한 굴뚝들' → 전국 추이)
                out.append({**c, "tool": "cannot", "args": {"why": "unsupported"}})
                continue
            elif tool in FORM_CARDS:  # 이름도 없으면 사과 대신 대상을 폼으로 묻는다
                known = {k: v for k, v in a.items() if k not in ("scope", "region", "region_not", "name", "then")}
                out.append({**c, "tool": "request_form", "args": {"card": tool, "missing": ["name"], "reason": "대상 굴뚝을 모름", "known": _known_ok(known)}})
                continue
        slots = _slots(tool)
        if "period" in a and slots and "period" not in slots:
            a.pop("period")
        if a.get("region"):
            a["region"] = _strip_region(str(a["region"]))
            if a.get("scope") in (None, "", "national") and "region" in slots:  # 지역이 있는데 범위가 전국이면 지역으로(12-05 측정: '그중 경기도만'에 울산이 섞임)
                a["scope"] = "region"
        if a.get("name") and _carried_name(tool, a, question, context):  # 목록·개수에 직전 대상만 이어 붙였다: 전국으로(12-07)
            a.pop("name")
            a["scope"] = "national"
        if a.get("name"):
            short = _short_name(str(a["name"]), question, context)
            if short != a["name"]:
                a["name"] = short
                if a.get("scope") == "stack_named" and not re.search(r"\d", short):
                    a["scope"] = "site_named"
            if a.get("scope") == "site_named" and _STACK_CODE.search(str(a["name"])) and _scope_ok(tool, "stack_named"):  # 굴뚝 번호가 있는데 사업장 범위(12-05 측정: 사업장 굴뚝을 합친 패턴)
                a["scope"] = "stack_named"
        out.append({**c, "tool": tool, "args": a})
    return out, []


_ASOF = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}) (?:측정분|판정) 기준")


def basis_text(history: list[dict] | None) -> str:
    """직전 답의 기준(물질·기간·자료 시각) 문장. 모델이 last_basis를 부르면 쓴다(12-05: 질문 알아보기는 정규식이 아니라 모델이). 직전 답이 없으면 빈 글."""
    if not history:
        return ""
    last = next((h for h in reversed(history) if isinstance(h, dict) and h.get("tool")), None)
    if not last:
        return ""
    from app.tools.core import ITEM_LABEL
    from app.tools.llm_schema import DEFAULTS

    tool, args = str(last["tool"]), dict(last.get("args") or {})
    dflt = DEFAULTS.get(tool, {})
    parts = []
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(tool)
    poll = args.get("pollutant") or dflt.get("pollutant") or ("nox" if h and "pollutant" in h.args and tool != "decision_status" else None)
    if poll:
        parts.append(f"물질 {ITEM_LABEL.get(str(poll), str(poll).upper())}")
    if last.get("period_label"):  # 그 답에 실제로 쓴 기간(도구가 정한 기본 기간 포함, 12-07)
        parts.append(f"기간 {last['period_label']}")
    elif args.get("date_from") or args.get("time_from"):
        a, b = args.get("date_from") or args.get("date") or "", args.get("date_to") or args.get("date_from") or ""
        parts.append(f"기간 {a}{' ' + str(args.get('time_from')) if args.get('time_from') else ''} ~ {b}{' ' + str(args.get('time_to')) if args.get('time_to') else ''}")
    elif args.get("period_a") or args.get("period_b"):  # 비교: 두 기간
        a, b = (_PERIOD_LABEL.get(str(args.get(k) or ""), str(args.get(k) or "")) for k in ("period_a", "period_b"))
        parts.append(f"기간 {a} 대 {b}" if args.get("compare_by", "period") == "period" else f"기간 {_PERIOD_LABEL.get(str(args.get('period') or 'yesterday'), '')}")
    elif args.get("period") == "date" and args.get("date"):
        parts.append(f"기간 {args['date']} 하루")
    else:
        per = args.get("period") or dflt.get("period")
        if per:
            parts.append(f"기간 {_PERIOD_LABEL.get(str(per), str(per))}")
    m = _ASOF.search(str(last.get("result") or ""))
    if last.get("as_of"):  # AI 판정은 측정 시각이 아니라 판정 시각(spec 324)
        parts.append(f"{'판정' if tool in ('decision_status', 'forecast') else '자료'} 기준 시각 {str(last['as_of']).replace('T', ' ')[:16]}")
    elif m:
        parts.append(f"자료 기준 시각 {m.group(1)}")
    if not parts:
        return ""
    tip = "다르게 보시려면 '지난 7일로'·'SOx로'처럼 이어서 물어봐 주십시오."
    calc = f" 값은 {last['calc']}" if last.get("calc") else ""  # 계산 방식(정상 관측만·상태 행 제외 등, 도구의 meta.basis)
    bases = [b for b in (last.get("bases") or []) if isinstance(b, dict) and (b.get("period") or b.get("as_of"))]
    if len(bases) > 1:  # 도구를 둘 이상 부른 답: 결과마다(12-07)
        lines = [f"- {b.get('title') or '결과'}: " + " · ".join(x for x in (f"기간 {b['period']}" if b.get("period") else "",
                 f"자료 기준 시각 {str(b['as_of']).replace('T', ' ')[:16]}" if b.get("as_of") else "") if x) for b in bases]
        head = f"직전 답의 기준은 결과마다 다음과 같습니다({parts[0]})." if parts[0].startswith("물질") else "직전 답의 기준은 결과마다 다음과 같습니다."
        return chr(10).join([head, *lines]) + calc + " " + tip
    return "직전 답의 기준은 " + " · ".join(parts) + "입니다." + calc + " " + tip


_PERIOD_LABEL = {"latest": "지금(가장 최근 값)", "today": "오늘 현재까지", "yesterday": "어제 하루", "h24": "최근 24시간", "h72": "최근 3일",
                 "week": "지난 7일", "this_week": "이번 주", "last_week": "지난주", "month": "이번 달", "last_month": "지난달"}

