"""칸 덮기 검사(2026-12-05): 질문에 나온 '알려진 낱말'이 모델이 고른 호출 칸 어디에도 없으면 모델에게 한 번만 다시 고르게 한다.

문구(어떻게 말했나)가 아니라 낱말(무엇을 말했나)을 본다. 낱말 사전은 정해진 목록이다:
지역 이름(DB의 시도·시군구 + 줄임말), SOx, 숫자 %(기준 대비·수신률), 'N곳·N개'(몇 곳), 'N시부터·까지'(시각), 상태 이름(가동중지·점검·보수·확인중·null).
'경기도 빼고'처럼 지역 뒤에 빼기 말이 오면 그 지역은 제외 칸(filter.region_not)에 있어야 한다.
모델이 빠뜨렸으면 칸을 채워 다시 부르고, 일부러 뺐으면 같은 호출을 다시 부르면 된다(재시도는 1회, 검사 실패로 사과하지 않는다).
호출이 정의·법령·찾기·폼뿐이면 검사하지 않는다('점검이 뭐야'는 상태 칸을 세는 질문이 아니다).

clean_filters: 거르기 칸의 지역 값이 실제 지역·사업장 이름이 아니면 버린다(12-05 측정: 모델이 'exclude_gyeonggi'를 지어냄).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from app.tools.core import REGION_ALIASES

SKIP_TOOLS = {"status_help", "search_law", "find", "site_info", "request_form", "cannot"}
_SUFFIX = re.compile(r"(특별자치도|특별자치시|특별시|광역시|도|시|군|구)$")
_NEG = r"\s*(?:은|는|을|를)?\s*(?:빼고|제외|말고|뺀)"
STATUS_VOCAB = ((re.compile(r"가동\s*(?:중지|중단|정지)"), "stopped", "가동중지"), (re.compile(r"점검"), "inspection", "점검"),
                (re.compile(r"보수\s*중|보수"), "maintenance", "보수"), (re.compile(r"확인\s*중"), "checking", "확인중"),
                (re.compile(r"\bnull\b|널\s*값", re.I), "null_value", "null 값"))
_SOX = re.compile(r"sox|so[x2]\b|황산화|아황산|황산", re.I)
_PCT = re.compile(r"(\d{1,3})\s*(?:%|퍼센트|프로)")
_COUNT = re.compile(r"(\d{1,2})\s*(?:곳|개)(?!\s*월)")
_HOUR = re.compile(r"(\d{1,2})\s*시\s*(?:부터|까지|~|에서|이후|이전)")

_cache: dict[str, Any] = {"at": 0.0, "regions": {}, "sites": []}


def _vocab(db: Any) -> tuple[dict[str, str], list[str]]:
    """(지역 낱말 → 정식 이름, 사업장 이름 목록). 10분 캐시. DB를 못 읽으면 빈 사전(검사를 건너뛴다)."""
    if time.monotonic() - _cache["at"] < 600 and _cache["regions"]:
        return _cache["regions"], _cache["sites"]
    regions: dict[str, str] = {}
    sites: list[str] = []
    try:
        for r in db.query("SELECT DISTINCT region_sido, region_sigungu FROM ref.site"):
            for full in (r.get("region_sido"), r.get("region_sigungu")):
                if not full:
                    continue
                regions[full] = full
                base = _SUFFIX.sub("", full)
                if len(base) >= 2:
                    regions.setdefault(base, full)
        for short, full in REGION_ALIASES.items():
            regions.setdefault(short, full)
        sites = [str(r["display_name"]) for r in db.query("SELECT display_name FROM ref.site")]
    except Exception:  # noqa: BLE001 검사는 덤이다
        return {}, []
    _cache.update(at=time.monotonic(), regions=regions, sites=sites)
    return regions, sites


def _flat(calls: list[dict[str, Any]]) -> str:
    return json.dumps([c.get("args") or {} for c in calls], ensure_ascii=False)


def _numbers(calls: list[dict[str, Any]]) -> set[float]:
    out: set[float] = set()

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out.add(float(v))
        elif isinstance(v, str):
            for m in re.findall(r"\d+(?:\.\d+)?", v):
                out.add(float(m))
    for c in calls:
        walk(c.get("args") or {})
    return out


def _regions_in(question: str, regions: dict[str, str], sites: list[str]) -> list[str]:
    """질문에 나온 지역 낱말(긴 것 먼저, 겹치면 하나만). 사업장 이름 안의 지역 낱말('포스코 광양제철소'의 광양)은 지역으로 세지 않는다."""
    q = question
    found: list[str] = []
    for tok in sorted(regions, key=len, reverse=True):
        if len(tok) < 2 or tok not in q:
            continue
        if any(tok in f for f in found):
            continue
        if any(tok in s and s.replace(" ", "")[:12] in q.replace(" ", "") for s in sites if tok in s):  # 질문에 그 사업장 이름이 통째로 있으면 이름의 일부
            continue
        found.append(tok)
    return found


def missing(question: str, calls: list[dict[str, Any]], db: Any) -> list[str]:
    """질문의 알려진 낱말 중 호출 칸에 없는 것(모델에게 보일 한 줄씩). 비면 통과."""
    data_calls = [c for c in calls if c.get("tool") not in SKIP_TOOLS]
    if not data_calls:
        return []
    text = _flat(data_calls)
    nums = _numbers(data_calls)
    out: list[str] = []
    regions, sites = _vocab(db)
    for tok in _regions_in(question, regions, sites):
        neg = re.search(re.escape(tok) + r"\S*" + _NEG, question)
        names = {tok, regions[tok], _SUFFIX.sub("", regions[tok])}
        if neg:
            excl = json.dumps([((c.get("args") or {}).get("filter") or {}).get("region_not") for c in data_calls], ensure_ascii=False)
            if not any(n and n in excl for n in names):
                out.append(f"질문은 '{tok}'을(를) 빼라고 했는데 제외 칸(filter.region_not)에 없습니다.")
        elif not any(n and n in text for n in names):
            out.append(f"질문의 지역 '{tok}'이(가) 호출 칸(region·filter.region·name)에 없습니다.")
    both = any(c.get("tool") == "decision_status" and not (c.get("args") or {}).get("pollutant") for c in data_calls)  # 판정은 물질을 비우면 NOx·SOx 둘 다
    if _SOX.search(question) and "sox" not in text.lower() and not both:
        out.append("질문의 물질 SOx가 호출 칸(pollutant)에 없습니다.")
    for m in _PCT.finditer(question):
        if float(m.group(1)) not in nums:
            out.append(f"질문의 '{m.group(0)}'이(가) 호출 칸(threshold·filter)에 없습니다.")
    for m in _COUNT.finditer(question):
        if any("top_n" in _slots(c["tool"]) for c in data_calls) and float(m.group(1)) not in nums:
            out.append(f"질문의 '{m.group(0)}'(몇 곳)이 호출 칸(top_n)에 없습니다.")
    for m in _HOUR.finditer(question):
        if not any(re.search(rf"\b0?{int(m.group(1))}:\d\d", str((c.get('args') or {}).get(k) or "")) for c in data_calls for k in ("time_from", "time_to")):
            out.append(f"질문의 시각 '{m.group(0)}'이(가) 호출 칸(time_from·time_to)에 없습니다.")
    for rx, st, word in STATUS_VOCAB:
        if rx.search(question) and st not in text:
            out.append(f"질문의 상태 '{word}'이(가) 호출 칸(status 등)에 없습니다.")
    return out


def _slots(tool: str) -> set[str]:
    from app.tools.plan_call import TOOLS

    h = TOOLS.get(tool)
    return set(h.args) if h else set()


def feedback(problems: list[str]) -> str:
    return ("[시스템 검사 결과이며 사용자의 말이 아닙니다] 실행하지 않았습니다. " + " ".join(problems)
            + " 빠뜨렸으면 그 칸을 채워 다시 부르고, 일부러 뺀 것이면 같은 호출을 그대로 다시 부르십시오.")


def clean_filters(calls: list[dict[str, Any]], db: Any) -> list[dict[str, Any]]:
    """거르기 칸의 지역 값이 실제 지역·사업장 이름의 일부가 아니면 버린다(지어낸 값)."""
    regions, sites = _vocab(db)
    if not regions:
        return calls
    out = []
    for c in calls:
        a = dict(c.get("args") or {})
        f = a.get("filter")
        if isinstance(f, dict):
            f = dict(f)
            for k in ("region", "region_not"):
                v = str(f.get(k) or "").replace(" ", "")
                if v and not any(v in r.replace(" ", "") or r.replace(" ", "") in v for r in regions) and not any(v in s.replace(" ", "") for s in sites):
                    f.pop(k)
            a["filter"] = f
        out.append({**c, "args": a})
    return out
