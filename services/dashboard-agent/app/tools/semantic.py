"""측정 자료 도구 하나(`data`) + 근거(`why`) + 기준 정보(`info`): 모델이 보는 도구 면(12-09, tool-redesign-draft.md C절).

전에는 데이터 Agent가 겹치는 도구 16개(value·rank·limit_status·signal·empty_cells·surge·screen …) 중에서 골랐다.
같은 질문이 여러 도구로 갈 수 있었고 정의(지금·단계·결측)가 도구 설명마다 따로 적혀 있었다.
이제 모델은 '무엇을(metric) 어떻게 모아(agg) 어떻게 묶어(by) 무엇만(거르기)' 칸만 고르고, 이 파일이 칸 → 내부 조회 함수로 옮긴다.
기존 함수가 그 조합을 그대로 하면 기존 함수로, 아니면 조립 조회(app/tools/compose.py: 칸 → SQL 하나)로 간다(12-09: 못 하는 조합을 두지 않는다).
Unsupported는 칸이 모자라 정말 답할 수 없을 때(비교 대상 없음 등)만.
"""

from __future__ import annotations

from typing import Any

METRICS = ("ratio", "value", "grade", "exceed", "empty", "change", "stacks")
AGGS = ("latest", "mean", "max", "min", "median", "stddev", "peak_time", "series", "headroom", "count", "any", "longest", "new", "rate", "rise", "between", "streak")
BY = ("stack", "site", "sido", "sigungu", "hour_of_day", "day", "status")
PRESETS = ("top5", "alerts", "rising_notice")
GRADES = ("주의", "경고", "위험", "초과")
EMPTY_REASONS = ("stopped", "no_signal", "maintenance", "inspection", "checking", "not_monitored", "null_value", "no_row", "breaks")
COMMON = ("scope", "name", "region", "pollutant", "period", "date", "date_from", "date_to", "time_from", "time_to", "days", "then", "filter")

# 옮겨 갈 수 있는 내부 도구(ALLOWED 검사에 쓴다)
TARGETS = frozenset({"value", "rank", "site_view", "trend", "limit_status", "empty_cells", "surge", "hour_pattern", "margin", "stack_summary",
                     "signal", "compare", "screen", "why_now", "device_suspect", "site_info", "find", "last_ok", "compose", "region_compare"})
OLD_ITEMS = ("nox", "sox")  # 기존 조회 함수가 받는 물질(하나씩). 그 밖·여럿은 조립 조회
CODE = {"dust": "tsp"}  # 모델 이름 → 관측 DB 코드


class Unsupported(ValueError):
    """이 칸 조합은 아직 조회하지 못한다(사용자에게 그대로 말할 이유)."""


def _common(a: dict) -> dict:
    return {k: a[k] for k in COMMON if a.get(k) not in (None, "", [], {})}


def _single(a: dict) -> bool:
    """대상이 이름 하나(굴뚝·사업장)인가."""
    return bool(a.get("name")) and a.get("scope") in (None, "", "stack_named", "site_named")


def resolve_data(a: dict) -> tuple[str, dict]:
    """data 칸 → (내부 도구, 칸). 기존 함수가 그 조합을 그대로 하면 기존 함수, 아니면 조립 조회(compose)."""
    base = _common(a)
    pol = str(a.get("pollutant") or "")
    items = ["nox", "sox"] if pol == "both" else ([CODE.get(pol, pol)] if pol else [])
    if pol == "both" or (pol and CODE.get(pol, pol) not in OLD_ITEMS):  # 기존 함수는 NOx·SOx 하나씩만: 물질 여럿·다른 물질은 조립 조회
        base.pop("pollutant", None)
        old_ok = False
    else:
        old_ok = True
    preset = a.get("preset")
    if preset:
        show = {"top5": "top5", "alerts": "alerts", "rising_notice": "rising"}.get(str(preset))
        if not show:
            raise Unsupported(f"모르는 묶음입니다: {preset}")
        return "screen", {k: v for k, v in base.items() if k in ("scope", "name", "region")} | {"show": show}
    metric, agg, by = a.get("metric") or "", a.get("agg") or "", a.get("by") or ""
    vs = a.get("vs") or {}
    if vs.get("same_region") and a.get("name"):  # '같은 지역 안에서 어느 정도야'(12-09): 사업장의 지역 안 위치
        return "region_compare", {k: v for k, v in base.items() if k in ("name", "pollutant", "period", "date")} | {"scope": "site_named"}
    pb = vs.get("period_b") if vs and not _single(a) else None  # 여러 곳을 두 시점으로(묶음 비교)는 조립 조회
    if pb or a.get("limit_scale") or by == "day":
        old_ok = False
    if vs and not pb:
        out = {**base, "measure": agg if agg in ("mean", "max", "min", "last") else "mean"}
        if vs.get("name_b"):
            return "compare", {**out, "compare_by": "target", "name_b": vs["name_b"]}
        if vs.get("period_b"):
            return "compare", {**out, "compare_by": "period", "period_a": a.get("period") or "today", "period_b": vs["period_b"]}
        raise Unsupported("무엇과 비교할지(다른 기간 또는 다른 대상)를 알려 주십시오.")
    vague = not any(a.get(k) not in (None, "", False) for k in ("metric", "agg", "by", "grade", "at_least", "empty_reason", "hours"))
    if vague and old_ok:  # 막연한 상태 질문: 굴뚝·사업장 하나면 한 장 요약, 여러 곳이면 지금 단계 현황
        if _single(a):
            return "stack_summary", base
        return "limit_status", {**base, "look": "now", "grade": "주의", "or_above": True}
    metric = metric or ("grade" if vague else "ratio")

    def comp(**over: Any) -> tuple[str, dict]:
        """조립 조회로(정의·계산은 app/tools/compose.py 한 곳)."""
        out = {**{k: v for k, v in base.items() if k != "pollutant"}, "items": items or ["nox"], "metric": metric, "agg": agg or "latest",
               **({"by": by} if by else {}), **({"period_b": pb} if pb else {}),
               **{k: a[k] for k in ("grade", "or_above", "at_least", "empty_reason", "sort", "top_n", "limit_scale") if a.get(k) not in (None, "", False)}}
        return "compose", {**out, **over}

    if not old_ok:
        if metric == "change" and agg in ("rise", ""):
            raise Unsupported("최근 몇 시간 급등은 NOx·SOx 하나씩 봅니다. 물질 하나를 골라 주십시오.")
        return comp()
    grade, or_above = a.get("grade"), bool(a.get("or_above"))
    if metric in ("ratio", "value"):
        agg = agg or "latest"
        if by == "hour_of_day" and agg != "series":
            return "hour_pattern", base
        if by in ("sido", "sigungu", "site", "status") or agg in ("median", "stddev") and not _single(a):
            return comp()
        if agg == "series":
            return ("trend", base) if _single(a) and by in ("", "stack") else comp()
        if agg == "headroom":
            return "margin", base
        if a.get("at_least") is not None:  # 'N% 이상인 곳'
            return "limit_status", {**base, "look": "now" if agg == "latest" else "any", "threshold": float(a["at_least"]), "at_least": True}
        if _single(a) and by != "stack":
            measure = {"latest": "last"}.get(agg, agg)
            if metric == "ratio" and measure == "last":
                measure = "ratio"
            return "value", {**base, "measure": measure}
        if _single(a) and by == "stack":  # 사업장의 굴뚝들
            return "site_view", {**base, "measure": agg if agg in ("max", "mean", "min") else "mean"}
        if agg not in ("latest", "max", "mean", "min"):
            return comp()
        return "rank", {**base, "metric": metric, "measure": "max" if agg == "latest" else agg, "period": "latest" if agg == "latest" and not base.get("period") else base.get("period"),
                        "direction": "low" if a.get("sort") == "low" else "high", **({"top_n": a["top_n"]} if a.get("top_n") else {})}
    if metric == "grade":
        if by in ("sido", "sigungu", "site", "status"):
            return "signal", {**base, "group_by": by}
        return "limit_status", {**base, "look": "now", **({"grade": grade, "or_above": or_above} if grade else {"grade": "주의", "or_above": True})}
    if metric == "exceed":
        if by in ("sido", "sigungu", "site", "hour_of_day") or agg in ("between", "rate"):
            return comp(agg={"any": "any", "longest": "longest"}.get(agg, "count"))
        look = {"any": "any", "count": "count", "longest": "duration", "new": "new", "latest": "now"}.get(agg or "any")
        if not look:
            return comp(agg="count")
        return "limit_status", {**base, "look": look, **({"since": a["since"]} if a.get("since") else {}), **({"condition": "near"} if a.get("near") else {})}
    if metric == "empty":
        if by in ("sido", "sigungu", "site", "hour_of_day") or agg == "rate" and not _single(a):
            return comp()
        focus = a.get("empty_reason") or "empty"
        if agg == "latest" and _single(a):
            return "last_ok", base
        return "empty_cells", {**base, "focus": focus, **({"top_n": a["top_n"]} if a.get("top_n") else {})}
    if metric == "change":
        if agg in ("rise", ""):
            return "surge", {**base, **({"hours": a["hours"]} if a.get("hours") else {})}
        return comp()
    if metric == "stacks":
        if by in ("sido", "sigungu", "site", "status"):  # '굴뚝 N개 이상 사업장'은 at_least → min_stacks
            return "signal", {**base, "group_by": by, **({"min_stacks": int(a["at_least"])} if a.get("at_least") and by == "site" else {})}
        return comp(agg="count")
    raise Unsupported(f"모르는 지표입니다: {metric}")


def resolve_why(a: dict) -> tuple[str, dict]:
    base = _common(a)
    return ("device_suspect", base) if a.get("about") == "device" else ("why_now", base)


def resolve_info(a: dict) -> tuple[str, dict]:
    base = _common(a)
    if a.get("query") and not a.get("name"):
        return "find", {"query": a["query"]}
    if a.get("about") == "first_data":
        return "last_ok", {**base, "view": "first"}
    return "site_info", base


RESOLVE = {"data": resolve_data, "why": resolve_why, "info": resolve_info}


def resolve(tool: str, args: dict[str, Any]) -> tuple[str, dict]:
    """모델 도구(data·why·info) → (내부 도구, 칸). 그 밖의 이름은 그대로."""
    fn = RESOLVE.get(tool)
    return fn(dict(args)) if fn else (tool, args)
