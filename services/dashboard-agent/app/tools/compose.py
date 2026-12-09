"""측정 자료 조립 조회(12-09, tool-redesign-draft.md C절): 범위 × 물질 × 기간 × 지표 × 집계 × 묶기 × 거르기 × 정렬 → SQL 하나.

모델은 칸만 고르고(app/tools/semantic.py) SQL은 여기서 만든다. 값은 모두 바인딩 인자다(칸 이름은 아래 표에서만 고른다).
규칙(정의는 여기 한 곳):
- 정상 값 = 상태 0이고 값이 있는 칸. 값 없는 칸은 0으로 채우지 않고 빼며, 몇 칸 뺐는지 함께 돌려준다.
- '지금'(latest) = 기간 안 굴뚝·물질마다 가장 최근 정상 값. 여러 굴뚝을 묶으면 그중 가장 높은 값(가장 나쁜 곳)과 그 굴뚝.
- 물질이 여럿이면 물질별로 나란히(묶기에 물질을 넣는다). 농도를 더하지 않는다.
- 빈 칸 = 기대 칸(기간의 30분 칸, 그 굴뚝이 그 물질을 기간 안에 한 번이라도 보낸 경우) − 정상 값 칸.
- 단계: 주의 70 · 경고 80 · 위험 90 · 초과 100(core.GRADES).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import (
    GRADES,
    ITEM_LABEL,
    SLOT,
    Db,
    Meta,
    Period,
    Scope,
    ToolResult,
    col,
    grade_of,
    unit_of,
)
from app.tools.queries_empty import REASONS

MAX_ROWS = 40
MAX_SERIES_GROUPS = 10
GRADE_LOW = dict(GRADES)
_VALID = "(m.status_code = 0 AND m.value IS NOT NULL)"

# 묶기 → (SQL 식, 표 머리)
DIMS = {
    "stack": ("st.display_name || ' 굴뚝 ' || st.stack_code", "굴뚝"),
    "site": ("st.display_name", "사업장"),
    "sido": ("coalesce(st.region_sido, '지역 없음')", "시·도"),
    "sigungu": ("coalesce(st.region_sido, '') || ' ' || coalesce(st.region_sigungu, '')", "시·군·구"),
    "pollutant": ("m.item", "물질"),
    "hour_of_day": ("lpad(extract(hour FROM m.measured_at)::int::text, 2, '0') || '시'", "시간대"),
    "day": ("to_char(m.measured_at, 'YYYY-MM-DD')", "날짜"),  # 날짜별('초과한 날이 며칠', 12-09)
}
METRIC_LABEL = {"ratio": "기준 대비(%)", "value": "측정값", "grade": "단계", "exceed": "초과", "empty": "빈 칸", "change": "변화(%p)", "stacks": "굴뚝 수"}
AGG_LABEL = {"latest": "지금", "mean": "평균", "max": "최고", "min": "최저", "median": "중앙값", "stddev": "표준편차", "peak_time": "가장 높던 시각",
             "series": "추이", "count": "수", "any": "있었던 굴뚝", "longest": "가장 오래", "rate": "비율", "between": "기간 처음→끝", "streak": "계속 오른 칸"}


class ComposeError(ValueError):
    """칸이 서로 말이 안 됨(사용자에게 그대로 말한다)."""


def _grain(period: Period) -> tuple[str, str]:
    """추이 묶음 크기: 하루 이하 30분, 7일 이하 1시간, 93일 이하 하루, 그보다 길면 주."""
    span = period.end - period.start
    if span <= timedelta(days=1):
        return "30m", "30분"
    if span <= timedelta(days=7):
        return "hour", "1시간"
    return ("day", "하루") if span <= timedelta(days=93) else ("week", "1주")


def _bucket(grain: str) -> str:
    return "m.measured_at" if grain == "30m" else f"date_trunc('{grain}', m.measured_at)"


def compose(db: Db, scope: Scope, items: list[str], period: Period, as_of: datetime | None, *, metric: str = "ratio", agg: str = "latest",
            by: list[str] | None = None, grade: str | None = None, or_above: bool = False, at_least: float | None = None,
            empty_reason: str | None = None, sort: str = "high", top_n: int | None = None, limit_scale: float | None = None) -> ToolResult:
    """limit_scale: 허용기준을 이 배율로 바꿨다고 가정(0.9 = 기준 10% 낮춤). 비율을 처음 읽을 때 한 번 나눠 초과·단계·순위가 모두 따른다."""
    by = [b for b in (by or []) if b]
    if len(items) > 1 and "pollutant" not in by:  # 물질 여럿: 합치지 않고 나란히
        by.append("pollutant")
    bad = [b for b in by if b not in DIMS and b != "time"]
    if bad:
        raise ComposeError(f"모르는 묶기입니다: {', '.join(bad)}")
    if agg == "series":
        by = ["time", *[b for b in by if b != "time"]]
    if len(by) > 3:
        raise ComposeError("묶기는 두 가지(추이면 시간 + 두 가지)까지입니다.")
    if metric == "grade" and agg not in ("latest", "count"):
        raise ComposeError("단계는 값에서 나온다: 지금 단계(latest)나 단계별 수(count)로 볼 수 있고 평균·최고는 기준 대비 %로 봅니다.")
    where, sp = scope.sql()
    grain, grain_label = _grain(period)
    dims_sql = [(_bucket(grain) if b == "time" else DIMS[b][0]) for b in by]
    heads = [(f"추이({grain_label})" if b == "time" else DIMS[b][1]) for b in by]
    gsel = ", ".join(f"{d} AS g{i}" for i, d in enumerate(dims_sql))
    if "site" in by:  # 숨은 칸: 다음 단계가 이 결과 전체를 대상으로 쓸 수 있게(12-09)
        gsel += ", min(st.site_id) AS site_id"
    if "stack" in by:
        gsel += ", min(st.stack_key) AS stack_key"
    gby = ", ".join(f"g{i}" for i in range(len(dims_sql)))
    base = f"""
        WITH st AS (SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu
                    FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}),
        m AS (SELECT m.stack_key, m.item, m.measured_at, m.value, m.ratio_pct{{scaled}} AS ratio_pct, m.status_code FROM obs.measurement_30m m
              JOIN st ON st.stack_key = m.stack_key WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s)"""
    args: list = [*sp, items, period.start, period.end]
    scale = None if limit_scale in (None, 1, 1.0) else float(limit_scale)
    if scale is not None and not 0.2 <= scale <= 3:
        raise ComposeError("기준 배율은 0.2~3 사이로 말해 주십시오(0.9 = 기준 10% 낮춤).")
    base = base.replace("{scaled}", f" / {scale:.4f}" if scale else "")
    if metric == "grade":
        return _grades(db, base, args, by, dims_sql, heads, scope, items, period, as_of, grade, or_above)
    unit = unit_of(items[0]) if len(items) == 1 else "값"
    vlabel, vunit = _value_label(metric, agg, unit)
    got = _value_sql(metric, agg, empty_reason, period)
    sel_val, extra_ctes, src = got[0], got[1], got[2]
    cte_args = list(got[3]) if len(got) > 3 else []
    having, hargs = [], []
    if at_least is not None and metric in ("ratio", "value", "change", "stacks", "exceed", "empty"):
        having.append("v >= %s")
        hargs.append(float(at_least))
    if grade and metric in ("ratio",) and agg in ("latest", "max", "mean"):
        low = GRADE_LOW[grade]
        having.append("v >= %s" if or_above else "v >= %s AND v < %s")
        hargs += [low] if or_above else [low, _next_low(grade)]
    if metric == "exceed" and at_least is None:  # '초과가 있던 곳'은 초과가 있는 묶음만(0인 묶음은 목록·다음 단계 대상이 아니다)
        having.append("v > 0")
    order = "v DESC NULLS LAST" if sort != "low" else "v ASC NULLS LAST"
    limit = MAX_ROWS if agg != "series" else 2000
    gcols = (gsel + ", ") if gsel else ""
    group = f"GROUP BY {gby}" if gby else ""
    sql = f"""{base}{extra_ctes}
        SELECT * FROM (SELECT {gcols}{sel_val} FROM {src} {group}) q
        {"WHERE " + " AND ".join(having) if having else ""}
        ORDER BY {(gby + ", ") if agg == "series" and gby else ""}{order}
        LIMIT {limit}"""  # 집계 값(v)으로 거르려면 한 겹 감싼다(HAVING은 별칭을 못 쓴다)
    rows = db.query(sql, [*args, *cte_args, *hargs])
    total = db.query(f"""{base} SELECT count(*) FILTER (WHERE {_VALID}) AS n_ok, count(*) FILTER (WHERE NOT {_VALID}) AS n_bad, count(DISTINCT m.stack_key) AS n_stacks FROM m""", args)[0]
    if agg == "series":
        rows = _top_series_groups(rows, len(by))
    if agg != "series":  # 묶기 없는 집계는 값이 없어도 한 줄이 나온다: 값 없는 줄은 결과가 아니다
        rows = [r for r in rows if r["v"] is not None]
    out = []
    for r in rows:
        row = {f"g{i}": (ITEM_LABEL.get(r[f"g{i}"], r[f"g{i}"]) if by[i] == "pollutant" else r[f"g{i}"]) for i in range(len(by))}
        row["v"] = None if r["v"] is None else (round(float(r["v"]), 2) if not isinstance(r["v"], datetime) else r["v"])
        if isinstance(row["v"], float) and row["v"].is_integer() and vunit in (None, "칸"):  # 개수·칸 수는 정수로
            row["v"] = int(row["v"])
        for k in ("who", "n", "site_id", "stack_key"):
            if k in r:
                row[k] = r[k]
        if metric in ("ratio",) and agg in ("latest", "max", "mean") and row["v"] is not None:
            row["grade"] = grade_of(row["v"])
        out.append(row)
    if top_n and agg != "series":
        out = out[: int(top_n)]
    cols = [col(f"g{i}", h) for i, h in enumerate(heads)] + [col("v", vlabel, vunit)]
    if out and "who" in out[0]:
        cols.append(col("who", "그 값의 굴뚝"))
    if out and "n" in out[0]:
        cols.append(col("n", "굴뚝 수"))
    if out and "grade" in out[0]:
        cols.append(col("grade", "단계"))
    what = f"{'·'.join(ITEM_LABEL[i] for i in items)} {METRIC_LABEL.get(metric, metric)} {AGG_LABEL.get(agg, agg)}"
    title = f"{scope.label} {what}" + (f" — {'·'.join(heads)}별" if heads else "")
    summary = {"n_rows": len(out), "n_stacks": int(total["n_stacks"]), "n_ok": int(total["n_ok"]), "n_excluded": int(total["n_bad"]),
               "metric": metric, "agg": agg, "by": by, "sort": sort}
    if out and agg != "series":
        summary["top"] = {**{heads[i]: out[0][f"g{i}"] for i in range(len(by))}, "값": out[0]["v"]}
    notices = [f"허용기준을 {scale:g}배로 바꿨다고 가정한 계산입니다(실제 기준·판정이 아닙니다)."] if scale else []
    if total["n_bad"]:
        notices.append(f"값이 없는 칸(점검·미수신 등 상태 이상) {int(total['n_bad'])}칸은 0이 아니라 빼고 계산했습니다.")
    if agg == "latest":
        notices.append("'지금'은 굴뚝·물질마다 기간 안 가장 최근 정상 값이며, 여러 굴뚝을 묶으면 그중 가장 높은 값입니다.")
    if agg == "series" and len(rows) and len({tuple(r[f"g{i}"] for i in range(1, len(by))) for r in rows}) >= MAX_SERIES_GROUPS:
        notices.append(f"묶음이 많아 기간 최고가 높은 {MAX_SERIES_GROUPS}개만 추이로 보여 드립니다.")
    meta = Meta(item="·".join(ITEM_LABEL[i] for i in items), period_label=period.label, start=period.start, end=period.end, as_of=as_of)
    if not out:
        notices.insert(0, "조건에 맞는 값이 없습니다.")
    return ToolResult("data", "ok" if out else "empty", title, cols, out, summary, meta, notices=notices)


def _next_low(grade: str) -> float:
    asc = sorted(GRADES, key=lambda g: g[1])
    names = [g[0] for g in asc]
    i = names.index(grade)
    return asc[i + 1][1] if i + 1 < len(asc) else 1e9


def _value_label(metric: str, agg: str, unit: str) -> tuple[str, str | None]:
    if metric == "ratio":
        return (f"기준 대비 {AGG_LABEL.get(agg, agg)}", "%") if agg != "peak_time" else ("가장 높던 시각", None)
    if metric == "value":
        return (f"측정값 {AGG_LABEL.get(agg, agg)}", unit) if agg != "peak_time" else ("가장 높던 시각", None)
    if metric == "exceed":
        return {"any": ("초과한 굴뚝 수", None), "count": ("초과 칸 수", "칸"), "longest": ("가장 오래 이어진 초과", "칸")}.get(agg, ("초과 칸 수", "칸"))
    if metric == "empty":
        return {"rate": ("빈 칸 비율", "%"), "longest": ("가장 오래 이어진 빈 칸", "칸")}.get(agg, ("빈 칸 수", "칸"))
    if metric == "change":
        return ("기간 처음→끝 변화", "%p") if agg != "streak" else ("끝까지 계속 오른 묶음 수", None)
    return ("굴뚝 수", None)


def _value_sql(metric: str, agg: str, empty_reason: str | None, period: Period) -> tuple[str, str, str]:
    """→ (값 식 'AS v' 포함, 더할 CTE, FROM 대상). 묶기 식은 st·m 칸을 쓴다(더한 CTE도 st·m 이름으로 낸다)."""
    col_ = "m.ratio_pct" if metric in ("ratio", "grade", "exceed", "change") else "m.value"
    if metric in ("ratio", "value"):
        if agg == "latest":  # 굴뚝·물질마다 가장 최근 정상 값 → 묶음 안 최고와 그 굴뚝
            cte = """, lt AS (SELECT DISTINCT ON (m.stack_key, m.item) m.* FROM m WHERE m.status_code = 0 AND m.value IS NOT NULL ORDER BY m.stack_key, m.item, m.measured_at DESC)"""
            src = "lt m JOIN st ON st.stack_key = m.stack_key"
            return (f"max({col_}) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY {col_} DESC NULLS LAST))[1] AS who, count(DISTINCT m.stack_key) AS n", cte, src)
        src = "m JOIN st ON st.stack_key = m.stack_key"
        fn = {"mean": f"avg({col_})", "max": f"max({col_})", "min": f"min({col_})", "median": f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {col_})",
              "stddev": f"stddev_samp({col_})", "series": f"max({col_})"}.get(agg)
        if agg == "peak_time":
            return (f"(array_agg(m.measured_at ORDER BY {col_} DESC NULLS LAST, m.measured_at) FILTER (WHERE {_VALID}))[1] AS v, max({col_}) FILTER (WHERE {_VALID}) AS peak", "", src)
        if fn is None:
            raise ComposeError(f"{METRIC_LABEL[metric]}는 지금·평균·최고·최저·중앙값·표준편차·추이·가장 높던 시각으로 볼 수 있습니다.")
        who = f", (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY {col_} DESC NULLS LAST) FILTER (WHERE {_VALID}))[1] AS who" if agg in ("max",) else ""
        return (f"{fn} FILTER (WHERE {_VALID}) AS v{who}, count(DISTINCT m.stack_key) AS n", "", src)
    if metric == "exceed":
        src = "m JOIN st ON st.stack_key = m.stack_key"
        ex = f"({_VALID} AND m.ratio_pct >= 100)"
        if agg in ("count", "latest", ""):
            return (f"count(*) FILTER (WHERE {ex}) AS v, count(DISTINCT m.stack_key) AS n", "", src)
        if agg == "any":
            return (f"count(DISTINCT m.stack_key) FILTER (WHERE {ex}) AS v, count(DISTINCT m.stack_key) AS n", "", src)
        if agg == "longest":  # 이어진 초과 칸(섬): 시각 − 순번×30분이 같으면 한 덩어리
            cte = f""", ex AS (SELECT m.*, m.measured_at - (row_number() OVER (PARTITION BY m.stack_key, m.item ORDER BY m.measured_at)) * interval '30 minutes' AS run
                             FROM m WHERE {ex}),
                   runs AS (SELECT stack_key, item, run, count(*) AS len, min(measured_at) AS measured_at FROM ex GROUP BY stack_key, item, run)"""
            return ("max(m.len) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY m.len DESC))[1] AS who", cte, "runs m JOIN st ON st.stack_key = m.stack_key")
        raise ComposeError("초과는 칸 수(count)·초과한 굴뚝 수(any)·가장 오래(longest)로 볼 수 있습니다. 새로 넘은 곳은 묶지 않은 목록으로 봅니다.")
    if metric == "empty":
        slots = max(period.slots, 0)
        bad = f"m.status_code IN ({','.join(map(str, REASONS[empty_reason][0]))})" if empty_reason in REASONS else None
        if agg == "longest":  # 정상 값 사이의 가장 긴 빈 구간(기간 앞·뒤 포함). 정상 값이 하나도 없으면 기간 전체
            cte = f""", ok AS (SELECT m.stack_key, m.item, m.measured_at,
                                    lag(m.measured_at) OVER (PARTITION BY m.stack_key, m.item ORDER BY m.measured_at) AS prev,
                                    lead(m.measured_at) OVER (PARTITION BY m.stack_key, m.item ORDER BY m.measured_at) AS nxt FROM m WHERE {_VALID}),
                   gl AS (SELECT stack_key, item, greatest(extract(epoch FROM measured_at - coalesce(prev + interval '30 minutes', %s::timestamp)),
                                    CASE WHEN nxt IS NULL THEN extract(epoch FROM %s::timestamp - (measured_at + interval '30 minutes')) ELSE 0 END) / 1800 AS len FROM ok),
                   lg AS (SELECT stack_key, item, max(len) AS len, NULL::timestamp AS measured_at FROM gl GROUP BY 1, 2
                          UNION ALL SELECT DISTINCT p.stack_key, p.item, {slots}, NULL::timestamp FROM m p
                          WHERE NOT EXISTS (SELECT 1 FROM ok o WHERE o.stack_key = p.stack_key AND o.item = p.item))"""
            return ("max(m.len) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY m.len DESC))[1] AS who", cte,
                    "lg m JOIN st ON st.stack_key = m.stack_key", [period.start, period.end])
        if agg == "rate":
            return (f"round(100.0 * (count(DISTINCT (m.stack_key, m.item)) * {slots} - count(*) FILTER (WHERE {_VALID})) / nullif(count(DISTINCT (m.stack_key, m.item)) * {slots}, 0), 1) AS v, count(DISTINCT m.stack_key) AS n", "", "m JOIN st ON st.stack_key = m.stack_key")
        if bad:
            return (f"count(*) FILTER (WHERE {bad}) AS v, count(DISTINCT m.stack_key) AS n", "", "m JOIN st ON st.stack_key = m.stack_key")
        return (f"count(DISTINCT (m.stack_key, m.item)) * {slots} - count(*) FILTER (WHERE {_VALID}) AS v, count(DISTINCT m.stack_key) AS n", "", "m JOIN st ON st.stack_key = m.stack_key")
    if metric == "change":
        if agg in ("between", ""):  # 굴뚝마다 기간 처음 정상 값 → 끝 정상 값, 묶음 안 가장 크게 오른 것
            cte = f""", fl AS (SELECT m.stack_key, m.item, (array_agg(m.ratio_pct ORDER BY m.measured_at))[1] AS first, (array_agg(m.ratio_pct ORDER BY m.measured_at DESC))[1] AS last,
                              max(m.measured_at) AS measured_at FROM m WHERE {_VALID} GROUP BY m.stack_key, m.item)"""
            return ("max(m.last - m.first) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY m.last - m.first DESC))[1] AS who",
                    cte, "fl m JOIN st ON st.stack_key = m.stack_key")
        if agg == "streak":  # 하루 평균이 끝까지 계속 오른 날 수(굴뚝마다) → 묶음 안 가장 긴 것
            cte = f""", dm AS (SELECT m.stack_key, m.item, date_trunc('day', m.measured_at) AS d, avg(m.ratio_pct) AS r FROM m WHERE {_VALID} GROUP BY 1, 2, 3),
                   up AS (SELECT stack_key, item, d, r > lag(r) OVER (PARTITION BY stack_key, item ORDER BY d) AS rose,
                                 row_number() OVER (PARTITION BY stack_key, item ORDER BY d DESC) AS back FROM dm),
                   sk AS (SELECT stack_key, item, coalesce(min(back) FILTER (WHERE NOT coalesce(rose, false)), max(back) + 1) - 1 AS len, max(d) AS measured_at FROM up GROUP BY stack_key, item)"""
            return ("max(m.len) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY m.len DESC))[1] AS who", cte, "sk m JOIN st ON st.stack_key = m.stack_key")
        raise ComposeError("변화는 기간 처음→끝(between)·끝까지 계속 오른 날(streak)로 볼 수 있습니다. 최근 몇 시간 급등은 rise.")
    if metric == "stacks":
        return ("count(DISTINCT m.stack_key) AS v", "", "m JOIN st ON st.stack_key = m.stack_key")
    raise ComposeError(f"모르는 지표입니다: {metric}")


def _grades(db: Db, base: str, args: list, by: list[str], dims_sql: list[str], heads: list[str], scope: Scope, items: list[str], period: Period,
            as_of: datetime | None, grade: str | None, or_above: bool) -> ToolResult:
    """단계: 굴뚝·물질마다 지금(기간 안 가장 최근 정상 값)의 단계 → 묶음별 단계 수, 또는 그 단계(이상) 굴뚝 목록."""
    rows = db.query(f"""{base}, lt AS (SELECT DISTINCT ON (m.stack_key, m.item) m.* FROM m WHERE {_VALID} ORDER BY m.stack_key, m.item, m.measured_at DESC)
        SELECT {", ".join(f"{d} AS g{i}" for i, d in enumerate(dims_sql)) + ", " if dims_sql else ""}st.display_name || ' 굴뚝 ' || st.stack_code AS who, m.stack_key, st.site_id, m.item, m.ratio_pct, m.measured_at
        FROM lt m JOIN st ON st.stack_key = m.stack_key""", args)
    names = [g[0] for g in sorted(GRADES, key=lambda g: g[1])]
    low = GRADE_LOW[grade] if grade else None
    hi = None if (not grade or or_above) else _next_low(grade)

    def keep(r: float) -> bool:
        return low is None or (r >= low and (hi is None or r < hi))

    meta = Meta(item="·".join(ITEM_LABEL[i] for i in items), period_label=period.label, start=period.start, end=period.end, as_of=as_of)
    if not by or by == ["pollutant"]:  # 목록: 그 단계(이상)인 굴뚝
        hits = sorted((r for r in rows if r["ratio_pct"] is not None and keep(float(r["ratio_pct"])) and (grade or float(r["ratio_pct"]) >= GRADE_LOW["주의"])),
                      key=lambda r: -float(r["ratio_pct"]))
        out = [{"who": r["who"], "item": ITEM_LABEL[r["item"]], "v": round(float(r["ratio_pct"]), 1), "grade": grade_of(float(r["ratio_pct"])), "at": r["measured_at"],
                "stack_key": r["stack_key"], "site_id": r["site_id"]} for r in hits[:MAX_ROWS]]
        counts = {n: sum(1 for r in rows if r["ratio_pct"] is not None and grade_of(float(r["ratio_pct"])) == n) for n in ("정상", *names)}
        cols = [col("who", "굴뚝"), col("item", "물질"), col("v", "지금 기준 대비", "%"), col("grade", "단계"), col("at", "측정 시각")]
        label = f"{grade}{' 이상' if or_above else ''}" if grade else "주의 이상"
        return ToolResult("data", "ok" if out else "empty", f"{scope.label} 지금 {label} 굴뚝", cols, out,
                          {"n_matched": len(hits), "n_stacks": len(rows), **{f"n_{k}": v for k, v in counts.items()}}, meta,
                          notices=[] if out else [f"지금 {label}인 굴뚝은 없습니다."])
    groups: dict[tuple, dict] = {}
    for r in rows:
        key = tuple(r[f"g{i}"] for i in range(len(by)))
        g = groups.setdefault(key, {"정상": 0, **{n: 0 for n in names}})
        if r["ratio_pct"] is not None:
            g[grade_of(float(r["ratio_pct"]))] += 1
    out = [{**{f"g{i}": (ITEM_LABEL.get(k[i], k[i]) if by[i] == "pollutant" else k[i]) for i in range(len(by))}, **{f"n_{n}": c for n, c in v.items()}}
           for k, v in sorted(groups.items(), key=lambda kv: tuple(-kv[1][n] for n in reversed(names)))]
    cols = [col(f"g{i}", h) for i, h in enumerate(heads)] + [col(f"n_{n}", f"{n}(굴뚝 수)") for n in reversed(names)] + [col("n_정상", "정상(굴뚝 수)")]
    return ToolResult("data", "ok" if out else "empty", f"{scope.label} 지금 단계별 굴뚝 수 — {'·'.join(heads)}별", cols, out[:MAX_ROWS],
                      {"n_groups": len(out), "n_stacks": len(rows)}, meta, notices=["단계는 굴뚝·물질마다 기간 안 가장 최근 정상 값으로 정합니다(주의 70·경고 80·위험 90·초과 100)."])


def _top_series_groups(rows: list[dict], n_dims: int) -> list[dict]:
    """추이 묶음이 많으면 기간 최고가 높은 MAX_SERIES_GROUPS개만."""
    if n_dims <= 1:
        return rows
    best: dict[tuple, float] = {}
    for r in rows:
        k = tuple(r[f"g{i}"] for i in range(1, n_dims))
        if r["v"] is not None:
            best[k] = max(best.get(k, -1e9), float(r["v"]))
    keep = {k for k, _ in sorted(best.items(), key=lambda kv: -kv[1])[:MAX_SERIES_GROUPS]}
    return [r for r in rows if tuple(r[f"g{i}"] for i in range(1, n_dims)) in keep]


_ = SLOT  # 30분 칸(기간 칸 수는 Period.slots)
