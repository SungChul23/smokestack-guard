"""모델이 고른 호출의 칸 정합성을 코드로 맞춘다(2026-12-05 재설계).

원칙(11-18 '정규식 관문'과 같은 방향): 질문의 뜻은 모델이 읽는다. 여기서는 질문 문구를 정규식으로 읽어 모델의 판단(도구·보기)을
덮어쓰지 않는다. 문구 규칙은 표현마다 늘어나고 서로 부딪혔다(12-05: '점검이 뭐야'가 상태 칸 세기로, '그중 100% 넘는 것만'이 근접 목록으로).
뜻을 모델에게 알려 주는 일은 도구 설명의 예시(app/orch/prompts.py)가, 모델이 빠뜨린 것을 찾는 일은 칸 덮기 검사(app/orch/coverage.py)가 한다.

여기 남는 것은 말과 상관없는 칸 정합성과 정해진 정책뿐이다.
- 칸 정합성: 지역이 있는데 범위가 전국 → 지역 범위, 이름에 굴뚝 번호가 있는데 범위가 사업장 → 굴뚝 범위(그 도구가 받으면),
  이름 자리에 숫자만('1') + 질문에 'N위' + 직전 답이 목록 → 직전 목록 + 이어 보기, 질문·맥락에 없는 사업장 이름 → 질문의 말로 줄여 후보,
  그 도구에 없는 기간 칸 버리기, 폼 known의 허용 값이 아닌 기간·물질 버리기, 지역 이름 끝 '권' 떼기.
- 기간은 모델이 고른 대로 둔다(12-05: 질문 문구로 덮어쓰던 규칙 제거). 허용 값이 아닌 기간만 버린다.
- 답 끝 안내(assumed_note), 직전 답의 기준 문장(basis_text: 모델이 last_basis를 부르면).
"""

from __future__ import annotations

import re
from typing import Any

from app.tools.core import PERIOD_IDS, norm_name
from app.tools.llm_schema import ARG_SPECS

WEEK_IDS = (*PERIOD_IDS, "week")
POLLUTANT_WORDS = re.compile(r"nox|sox|no[xsk]?\b|so[xn]?\b|질소|황산|황산화|먼지|tsp|염화|불화|암모니아|일산화|hcl|hf|nh3|\bco\b|오염\s*물질", re.I)
_CORP = re.compile(r"㈜|\(주\)|주식회사|\(사업장\)")
_STACK_CODE = re.compile(r"\d{1,3}(?:-\d{1,2})?\s*(?:번|호기?)\s*(?:굴뚝)?|굴뚝\s*\d{1,3}")
_RANK_REF = re.compile(r"(\d{1,2})\s*(?:위|번째|등)|(첫|두|세|네|다섯)\s*번째")
_KO_NUM = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}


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


def _then_from_list(question: str, tool: str, a: dict, prev: dict | None) -> dict | None:
    """이름 자리에 숫자만 왔는데('1') 질문이 'N위'를 가리키고 직전 답이 목록이면 직전 목록 + 이어 보기로(직전 답에 이름이 없을 때, 12-05 측정)."""
    from app.tools.llm_schema import CHAIN_FROM, CHAIN_TO, THEN_SPEC

    m = _RANK_REF.search(question)
    if not (m and prev and prev.get("tool") in CHAIN_FROM and tool in CHAIN_TO):
        return None
    name = str(a.get("name") or "").strip()
    if name and not re.fullmatch(r"\d{1,2}\s*(?:위|번째|등|번)?", name):
        return None
    pick = int(m.group(1)) if m.group(1) else _KO_NUM[m.group(2)]
    then = {"tool": tool, "pick": pick, **{k: v for k, v in a.items() if k in THEN_SPEC["properties"] and k not in ("tool", "pick")}}
    return {"tool": prev["tool"], "args": {**{k: v for k, v in (prev.get("args") or {}).items() if k != "then"}, "then": then}}


def _slots(tool: str) -> set[str]:
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(tool)
    return set(h.args) if h else set()


def _scope_ok(tool: str, scope: str) -> bool:
    from app.tools.llm_schema import tool_schema

    enum = ((tool_schema(tool) or {}).get("properties", {}).get("scope") or {}).get("enum")
    return not enum or scope in enum


def fix_calls(question: str, calls: list[dict[str, Any]], context: set[str] | None = None, prev: dict | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """(정합성을 맞춘 호출, 안내). 도구는 바꾸지 않는다(이어 보기로 감싸는 경우만 직전 목록 도구). 호출 dict의 다른 키(id 등)는 그대로."""
    context = context or set()
    notes: list[str] = []
    out = []
    for c in calls:
        tool, a = c["tool"], dict(c.get("args") or {})
        chained = _then_from_list(question, tool, a, prev)
        if chained:
            notes.append(f"직전 목록의 {chained['args']['then']['pick']}위 굴뚝으로 이어서 봤습니다.")
            out.append({**c, **chained})
            continue
        if tool == "request_form":
            known = _known_ok(a.get("known"))
            if known.get("region"):
                known["region"] = _strip_region(str(known["region"]))
            a["known"] = known
            card = str(a.get("card") or "")
            from app.tools.llm_schema import tool_schema, validate_call
            from app.tools.plan_call import CARD_ONLY

            if known.get("name") and not a.get("missing") and card not in CARD_ONLY and tool_schema(card):  # 카드 전용(비교 등)은 폼에서 나머지 칸을 받는다  # 대상 이름을 이미 말했는데 폼: 물을 칸이 없으면 그 도구를 바로(12-05 Haiku '가나에너지 2번 굴뚝으로')
                direct = {k: v for k, v in known.items() if k in ((tool_schema(card) or {}).get("properties") or {})}
                direct.setdefault("scope", "stack_named" if re.search(r"\d", str(known["name"])) else "site_named")
                if not _scope_ok(card, direct["scope"]):
                    direct["scope"] = "site_named"
                if not validate_call(card, direct):
                    out.append({**c, "tool": card, "args": direct})
                    continue
            out.append({**c, "args": a})
            continue
        slots = _slots(tool)
        if a.get("period") and a["period"] not in WEEK_IDS:  # 허용 값이 아닌 기간(h96·'일주일')은 버린다(기본값으로)
            a.pop("period")
        if "period" in a and slots and "period" not in slots:
            a.pop("period")
        if a.get("region"):
            a["region"] = _strip_region(str(a["region"]))
            if a.get("scope") in (None, "", "national") and "region" in slots:  # 지역이 있는데 범위가 전국이면 지역으로(12-05 측정: '그중 경기도만'에 울산이 섞임)
                a["scope"] = "region"
        if a.get("name"):
            short = _short_name(str(a["name"]), question, context)
            if short != a["name"]:
                a["name"] = short
                if a.get("scope") == "stack_named" and not re.search(r"\d", short):
                    a["scope"] = "site_named"
            if a.get("scope") == "site_named" and _STACK_CODE.search(str(a["name"])) and _scope_ok(tool, "stack_named"):  # 굴뚝 번호가 있는데 사업장 범위(12-05 측정: 사업장 굴뚝을 합친 패턴)
                a["scope"] = "stack_named"
        out.append({**c, "tool": tool, "args": a})
    return out, list(dict.fromkeys(notes))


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
    if args.get("date_from") or args.get("time_from"):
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
    if m:
        parts.append(f"자료 기준 시각 {m.group(1)}")
    if not parts:
        return ""
    return "직전 답의 기준은 " + " · ".join(parts) + "입니다. 다르게 보시려면 '지난 7일로'·'SOx로'처럼 이어서 물어봐 주십시오."


_PERIOD_WORDS = re.compile(r"지금|현재|최근|최신|오늘|어제|그제|그저께|이번|지난|일주일|주간|\d+\s*(?:일|시간|주|월)|하루|이틀|사흘|달|월\b|\d{1,2}\s*[./-]\s*\d{1,2}|날짜")
_PERIOD_LABEL = {"latest": "지금(가장 최근 값)", "today": "오늘 현재까지", "yesterday": "어제 하루", "h24": "최근 24시간", "h72": "최근 3일",
                 "week": "지난 7일", "month": "이번 달", "last_month": "지난달"}
_NO_NOTE_TOOLS = ("find", "site_info", "status_help", "search_law")


def assumed_note(question: str, plans: list[dict[str, Any]], notes: list[str]) -> str:
    """답 끝 한 줄: 질문에 없던 값(물질·기간)을 무엇으로 봤는지 + 코드가 맞춘 것. 없으면 빈 글.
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
