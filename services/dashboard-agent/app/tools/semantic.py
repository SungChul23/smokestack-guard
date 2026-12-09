"""측정 자료 도구 하나(`data`) + 근거(`why`) + 기준 정보(`info`): 모델이 보는 도구 면(12-09, tool-redesign-draft.md C절).

전에는 데이터 Agent가 겹치는 도구 16개(value·rank·limit_status·signal·empty_cells·surge·screen …) 중에서 골랐다.
같은 질문이 여러 도구로 갈 수 있었고 정의(지금·단계·결측)가 도구 설명마다 따로 적혀 있었다.
이제 모델은 '무엇을(metric) 어떻게 모아(agg) 어떻게 묶어(by) 무엇만(거르기)' 칸만 고르고, 이 파일이 칸 → 내부 조회 함수로 옮긴다.
내부 함수는 그대로 두고 옮기는 표만 여기 한 곳에 둔다(연결 단계). 옮길 수 없는 조합은 조용히 다른 도구로 바꾸지 않고 Unsupported로 알린다.
"""

from __future__ import annotations

from typing import Any

METRICS = ("ratio", "value", "grade", "exceed", "empty", "change", "stacks")
AGGS = ("latest", "mean", "max", "min", "median", "stddev", "peak_time", "series", "headroom", "count", "any", "longest", "new", "rate", "rise", "between")
BY = ("stack", "site", "sido", "sigungu", "hour_of_day", "status")
PRESETS = ("top5", "alerts", "rising_notice")
GRADES = ("주의", "경고", "위험", "초과")
EMPTY_REASONS = ("stopped", "no_signal", "maintenance", "inspection", "checking", "not_monitored", "null_value", "no_row", "breaks")
COMMON = ("scope", "name", "region", "pollutant", "period", "date", "date_from", "date_to", "time_from", "time_to", "days", "then", "filter")

# 옮겨 갈 수 있는 내부 도구(ALLOWED 검사에 쓴다)
TARGETS = frozenset({"value", "rank", "site_view", "trend", "limit_status", "empty_cells", "surge", "hour_pattern", "margin", "stack_summary",
                     "signal", "compare", "screen", "why_now", "device_suspect", "site_info", "find", "last_ok"})


class Unsupported(ValueError):
    """이 칸 조합은 아직 조회하지 못한다(사용자에게 그대로 말할 이유)."""


def _common(a: dict) -> dict:
    return {k: a[k] for k in COMMON if a.get(k) not in (None, "", [], {})}


def _single(a: dict) -> bool:
    """대상이 이름 하나(굴뚝·사업장)인가."""
    return bool(a.get("name")) and a.get("scope") in (None, "", "stack_named", "site_named")


def resolve_data(a: dict) -> tuple[str, dict]:
    """data 칸 → (내부 도구, 칸)."""
    base = _common(a)
    preset = a.get("preset")
    if preset:
        show = {"top5": "top5", "alerts": "alerts", "rising_notice": "rising"}.get(str(preset))
        if not show:
            raise Unsupported(f"모르는 묶음입니다: {preset}")
        return "screen", {k: v for k, v in base.items() if k in ("scope", "name", "region")} | {"show": show}
    metric, agg, by = a.get("metric") or "", a.get("agg") or "", a.get("by") or ""
    vs = a.get("vs") or {}
    if vs:
        out = {**base, "measure": agg if agg in ("mean", "max", "min", "last") else "mean"}
        if vs.get("name_b"):
            return "compare", {**out, "compare_by": "target", "name_b": vs["name_b"]}
        if vs.get("period_b"):
            return "compare", {**out, "compare_by": "period", "period_a": a.get("period") or "today", "period_b": vs["period_b"]}
        raise Unsupported("무엇과 비교할지(다른 기간 또는 다른 대상)가 없습니다.")
    if not any(a.get(k) not in (None, "", False) for k in ("metric", "agg", "by", "grade", "at_least", "empty_reason", "hours")):  # 막연한 상태 질문: 굴뚝·사업장 하나면 한 장 요약, 여러 곳이면 지금 단계 현황
        if _single(a):
            return "stack_summary", base
        metric = "grade"
    metric = metric or "ratio"
    grade, or_above = a.get("grade"), bool(a.get("or_above"))
    if metric in ("ratio", "value"):
        agg = agg or "latest"
        if by == "hour_of_day":
            return "hour_pattern", base
        if by in ("sido", "sigungu", "status"):
            raise Unsupported("지역별·상태별로 묶은 값 집계는 아직 하지 못합니다. 굴뚝 순위나 지역 하나의 값으로 볼 수 있습니다.")
        if agg == "series":
            if not _single(a):
                raise Unsupported("추이는 굴뚝 하나 또는 사업장 하나만 볼 수 있습니다.")
            return "trend", base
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
            raise Unsupported("여러 곳의 순위는 지금 값·최고·평균·최저로만 볼 수 있습니다.")
        return "rank", {**base, "metric": metric, "measure": "max" if agg == "latest" else agg, "period": "latest" if agg == "latest" and not base.get("period") else base.get("period"),
                        "direction": "low" if a.get("sort") == "low" else "high", **({"top_n": a["top_n"]} if a.get("top_n") else {})}
    if metric == "grade":
        if by in ("sido", "sigungu", "site", "status"):
            return "signal", {**base, "group_by": by}
        return "limit_status", {**base, "look": "now", **({"grade": grade, "or_above": or_above} if grade else {"grade": "주의", "or_above": True})}
    if metric == "exceed":
        if by in ("sido", "sigungu", "site"):
            raise Unsupported("지역별·사업장별 초과 묶음은 아직 하지 못합니다. 초과한 굴뚝 목록(지역이면 사업장별로 묶여 나옴)으로 볼 수 있습니다.")
        look = {"any": "any", "count": "count", "longest": "duration", "new": "new", "latest": "now"}.get(agg or "any")
        if not look:
            raise Unsupported("초과는 지금·한 번이라도·횟수·가장 오래·새로 넘음으로 볼 수 있습니다.")
        return "limit_status", {**base, "look": look, **({"since": a["since"]} if a.get("since") else {}), **({"condition": "near"} if a.get("near") else {})}
    if metric == "empty":
        focus = a.get("empty_reason") or ("breaks" if agg == "count" and a.get("breaks") else "empty")
        if agg == "latest" and _single(a):
            return "last_ok", base
        return "empty_cells", {**base, "focus": focus, **({"top_n": a["top_n"]} if a.get("top_n") else {})}
    if metric == "change":
        if agg in ("rise", ""):
            return "surge", {**base, **({"hours": a["hours"]} if a.get("hours") else {})}
        raise Unsupported("변화는 지금 최근 N시간 급등(rise)만 볼 수 있습니다. 두 기간 비교는 vs를 씁니다.")
    if metric == "stacks":
        return "signal", {**base, "group_by": by or "sido"}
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
