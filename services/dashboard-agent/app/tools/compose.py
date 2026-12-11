"""측정 자료 조립 조회(12-09, tool-redesign-draft.md C절): 범위 × 물질 × 기간 × 지표 × 집계 × 묶기 × 거르기 × 정렬 → SQL 하나.

모델은 칸만 고르고(app/tools/semantic.py) SQL은 여기서 만든다. 값은 모두 바인딩 인자다(칸 이름은 아래 표에서만 고른다).
규칙(정의는 여기 한 곳):
- 정상 값 = 상태 0이고 값이 있는 칸. 값 없는 칸은 0으로 채우지 않고 빼며, 몇 칸 뺐는지 함께 돌려준다.
- '지금'(latest) = 기간 안 굴뚝·물질마다 가장 최근 정상 값. 여러 굴뚝을 묶으면 그중 가장 높은 값(가장 나쁜 곳)과 그 굴뚝.
- 물질이 여럿이면 물질별로 나란히(묶기에 물질을 넣는다). 농도를 더하지 않는다.
- 빈 칸 = 기대 칸(기간의 30분 칸, 그 굴뚝이 그 물질을 기간 안 또는 기간 끝 앞 7일 안에 한 번이라도 보낸 경우) − 정상 값 칸.
- 새로 넘음 = 기간 안에 초과가 있고, 기간 바로 앞(24시간 안) 정상 값은 초과가 아니던 굴뚝·물질(limit_status의 new와 같다).
- 단계별 굴뚝 수(grade+count)는 굴뚝마다 물질 중 가장 높은 단계 하나로 센다. 값이 없는 굴뚝은 정상이 아니라 '값 없음'.
- 단계: 주의 70 · 경고 80 · 위험 90 · 초과 100% 이상(core.grade_of).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise

from app.tools.core import (
    ALL_ITEMS,
    EXCEED_SQL,
    GRADE_RANK,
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
    grade_sql,
    stacks_on,
    stacks_sql,
    unit_of,
)
from app.tools.queries_empty import REASONS
from app.tools.queries_facts import _pct, condition

MAX_ROWS = 40
MAX_SERIES_GROUPS = 10
_VALID = "(m.status_code = 0 AND m.value IS NOT NULL)"

# 묶기 → (SQL 식, 표 머리)
DIMS = {
    "stack": ("st.display_name || ' 굴뚝 ' || st.stack_code", "굴뚝"),
    "site": ("st.display_name", "사업장"),
    "sido": ("coalesce(st.region_sido, '지역 없음')", "시·도"),
    "sigungu": ("coalesce(st.region_sido, '') || ' ' || coalesce(st.region_sigungu, '')", "시·군·구"),
    "pollutant": ('m.item COLLATE "C"', "물질"),
    "hour_of_day": ("(lpad(extract(hour FROM m.measured_at)::int::text, 2, '0') || '시') COLLATE \"C\"", "시간대"),
    "day": ("to_char(m.measured_at, 'YYYY-MM-DD') COLLATE \"C\"", "날짜"),  # 날짜별('초과한 날이 며칠', 12-09)
}
METRIC_LABEL = {"ratio": "기준 대비(%)", "value": "측정값", "grade": "단계", "exceed": "초과", "empty": "빈 칸", "change": "변화(%p)", "stacks": "굴뚝 수"}
AGG_LABEL = {"latest": "지금", "mean": "평균", "max": "최고", "min": "최저", "median": "중앙값", "stddev": "표준편차", "peak_time": "가장 높던 시각",
             "series": "추이", "count": "수", "any": "있었던 굴뚝", "longest": "가장 오래", "rate": "비율", "new": "새로 넘음", "between": "기간 처음→끝", "streak": "계속 오른 칸"}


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


def _fit_grain(period: Period) -> tuple[str, str]:
    """시각별(by=time) 묶음 크기: 표가 화면·모델 행 수(40) 안에 들어가는 가장 잘은 크기(앞만 잘려 최근 값이 빠지지 않게)."""
    hours = (period.end - period.start) / timedelta(hours=1)
    for h, grain, label in ((0.5, "30m", "30분"), (1, "hour", "1시간"), (3, "3h", "3시간"), (6, "6h", "6시간"), (24, "day", "하루")):
        if hours / h <= MAX_ROWS - 2:
            return grain, label
    return "week", "1주"


def _bucket(grain: str) -> str:
    if grain in ("3h", "6h"):
        n = int(grain[0])
        return f"date_trunc('day', m.measured_at) + floor(extract(hour FROM m.measured_at) / {n}) * interval '{n} hours'"
    return "m.measured_at" if grain == "30m" else f"date_trunc('{grain}', m.measured_at)"


def compose(db: Db, scope: Scope, items: list[str], period: Period, as_of: datetime | None, *, metric: str = "ratio", agg: str = "latest",
            by: list[str] | None = None, grade: str | None = None, or_above: bool = False, at_least: float | None = None, below: float | None = None,
            empty_reason: str | None = None, sort: str = "high", top_n: int | None = None, limit_scale: float | None = None, every: bool = False, peaks: bool = False, per_stack: bool = False) -> ToolResult:
    """every: 거르기·40행 한도 없이 모든 묶음(두 시점 비교의 비교 쪽). limit_scale: 허용기준을 이 배율로 바꿨다고 가정(0.9 = 기준 10% 낮춤). 비율을 처음 읽을 때 한 번 나눠 초과·단계·순위가 모두 따른다."""
    by = [b for b in (by or []) if b]
    stage_count = metric == "grade" and agg == "count"  # 굴뚝마다 가장 높은 단계 하나로 센다: 물질로 나누지 않는다
    if len(items) > 1 and "pollutant" not in by and not stage_count:  # 물질 여럿: 합치지 않고 나란히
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
    timed = "time" in by
    grain, grain_label = _grain(period) if agg == "series" or not timed else _fit_grain(period)
    dims_sql = [(_bucket(grain) if b == "time" else DIMS[b][0]) for b in by]
    heads = [(f"추이({grain_label})" if b == "time" else DIMS[b][1]) for b in by]
    gsel = ", ".join(f"{d} AS g{i}" for i, d in enumerate(dims_sql))
    if "site" in by:  # 숨은 칸: 다음 단계가 이 결과 전체를 대상으로 쓸 수 있게(12-09)
        gsel += ", min(st.site_id) AS site_id"
    if "stack" in by:
        gsel += ", min(st.stack_key) AS stack_key, min(st.site_id) AS n_site_key"
    gby = ", ".join(f"g{i}" for i in range(len(dims_sql)))
    gorder = ", ".join(f"g{i}" if b == "time" else f'g{i} COLLATE "default"' for i, b in enumerate(by))  # 값이 같은 줄의 순서는 언어 순서(묶은 뒤라 줄이 적다)
    base = f"""
        WITH st AS ({stacks_sql(where)}),
        m AS (SELECT st.stack_key, m.item, m.measured_at, m.value, m.ratio_pct{{scaled}} AS ratio_pct, m.status_code FROM obs.measurement_30m m
              JOIN st ON {stacks_on(scope, "m")} WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s)"""
    args: list = [*sp, items, period.start, period.end]
    scale = None if limit_scale in (None, 1, 1.0) else float(limit_scale)
    if scale is not None and not 0.2 <= scale <= 3:
        raise ComposeError("기준 배율은 0.2~3 사이로 말해 주십시오(0.9 = 기준 10% 낮춤).")
    base = base.replace("{scaled}", f" / {scale:.4f}" if scale else "")
    if metric == "grade":
        return _grades(db, base, args, by, dims_sql, heads, scope, items, period, as_of, grade, or_above, stage_count)
    if metric == "empty" and any(b in ("time", "day", "hour_of_day") for b in by):
        raise ComposeError("값이 빈 칸은 굴뚝·사업장·지역별로 셉니다(시각·날짜별로는 세지 않습니다).")
    unit = unit_of(items[0]) if len(items) == 1 else "값"
    vlabel, vunit = _value_label(metric, agg, unit)
    then = agg == "latest" and period.id == "at_time"  # 지난 시각 하나의 값을 '지금'이라 부르지 않는다
    if then:
        vlabel = vlabel.replace(AGG_LABEL[agg], "그 시각")
    got = _value_sql(metric, agg, empty_reason, period, items, stacks_on(scope, "o"))
    sel_val, extra_ctes, src = got[0], got[1], got[2]
    peaks = peaks and (metric == "ratio" and agg == "mean" or metric == "value" and agg in ("mean", "max", "latest"))
    if peaks:  # 평균 옆에 최고와 초과 칸 수(12-10: 시간 평균 80%가 그 안의 120% 초과를 가렸다)
        sel_val += f", max(m.ratio_pct) FILTER (WHERE {_VALID}) AS top, avg(m.ratio_pct) FILTER (WHERE {_VALID}) AS mean_pct, count(*) FILTER (WHERE {_VALID} AND m.ratio_pct {EXCEED_SQL}) AS n_over"
        if "stack" not in by:  # 흐름의 최고가 언제였는지(12-10: 시각을 주지 않자 다른 물질의 시각을 붙였다)
            sel_val += f", (array_agg(m.measured_at ORDER BY m.ratio_pct DESC, m.measured_at) FILTER (WHERE {_VALID} AND m.ratio_pct IS NOT NULL))[1] AS top_at"
    cte_args = list(got[3]) if len(got) > 3 else []
    having, hargs = [], []
    if at_least is not None and metric in ("ratio", "value", "change", "stacks", "exceed", "empty"):
        having.append("v >= %s")
        hargs.append(float(at_least))
    if below is not None and metric == "ratio":
        having.append("v < %s")
        hargs.append(float(below))
    if grade and metric in ("ratio",) and agg in ("latest", "max", "mean"):
        having.append(grade_sql("v", grade, or_above))
    if metric in ("exceed", "empty") and at_least is None:  # '초과가 있던 곳'은 초과가 있는 묶음만(0인 묶음은 목록·다음 단계 대상이 아니다)
        having.append("v > 0")
    order = "v DESC NULLS LAST" if sort != "low" else "v ASC NULLS LAST"
    if metric == "exceed" and agg == "new":  # 40행으로 잘라도 높았던 곳이 남게
        order += ", peak DESC NULLS LAST"
    if metric == "value" and len(items) > 1:  # 물질마다 농도 단위가 달라 섞어 줄 세우지 않는다
        order = f"g{by.index('pollutant')}, {order}"
    if every:
        having, hargs = [], []
    limit = 2000 if timed or every else MAX_ROWS
    per_stack = per_stack and by == ["stack", "pollutant"] and not every  # 굴뚝 순위: 굴뚝마다 가장 앞서는 물질 한 줄(같은 굴뚝이 물질 수만큼 나오지 않게)
    also = per_stack and metric == "ratio" and bool(having)  # 조건으로 거른 목록: 굴뚝마다 한 줄이되 조건에 든 물질은 모두 적는다(12-10 팀 시험: 74곳인데 76줄)
    hits = ", array_agg(g1) OVER (PARTITION BY stack_key) AS hit_items, array_agg(v) OVER (PARTITION BY stack_key) AS hit_vals" if also else ""
    n_all = "(SELECT count(*) FROM q WHERE v IS NOT NULL) AS n_all" + (", (SELECT count(DISTINCT stack_key) FROM q WHERE v IS NOT NULL) AS n_all_stacks, (SELECT count(DISTINCT n_site_key) FROM q WHERE v IS NOT NULL) AS n_all_sites" if "stack" in by else "")
    gcols = (gsel + ", ") if gsel else ""
    group = f"GROUP BY {gby}" if gby else ""
    sql = f"""{base}{extra_ctes},
        q AS (SELECT {"DISTINCT ON (stack_key) " if per_stack else ""}*{hits} FROM (SELECT {gcols}{sel_val} FROM {src} {group}) q0 {"WHERE " + " AND ".join(having) if having else ""}{f" ORDER BY stack_key, {order}, g1" if per_stack else ""})
        SELECT q.*, {n_all} FROM q
        ORDER BY {(gorder + ", ") if timed and gorder else ""}{order}{(", " + gorder) if gorder else ""}
        LIMIT {limit}"""  # 집계 값(v)으로 거르려면 한 겹 감싼다(HAVING은 별칭을 못 쓴다)
    rows = db.query(sql, [*args, *cte_args, *hargs])
    total = db.query(f"""{base} SELECT count(*) FILTER (WHERE {_VALID}) AS n_ok, count(*) FILTER (WHERE NOT {_VALID}) AS n_bad, count(DISTINCT m.stack_key) AS n_stacks FROM m""", args)[0]
    if timed:
        rows = _top_series_groups(rows, len(by))
    else:  # 묶기 없는 집계는 값이 없어도 한 줄이 나온다: 값 없는 줄은 결과가 아니다
        rows = [r for r in rows if r["v"] is not None]
    out = []
    for r in rows:
        row = {f"g{i}": (ITEM_LABEL.get(r[f"g{i}"], r[f"g{i}"]) if by[i] == "pollutant" else r[f"g{i}"]) for i in range(len(by))}
        row["v"] = None if r["v"] is None else (round(float(r["v"]), 2) if not isinstance(r["v"], datetime) else r["v"])
        if isinstance(row["v"], float) and row["v"].is_integer() and vunit in (None, "칸"):  # 개수·칸 수는 정수로
            row["v"] = int(row["v"])
        for k in ("who", "n", "site_id", "stack_key", "at", "top_at"):
            if k in r:
                row[k] = r[k]
        if peaks:
            if metric == "value" and agg == "mean":
                row["mean_pct"] = None if r["mean_pct"] is None else round(float(r["mean_pct"]), 1)
            row.update(top=None if r["top"] is None else round(float(r["top"]), 1), n_over=int(r["n_over"]), top_grade=grade_of(None if r["top"] is None else float(r["top"])))
        if r.get("peak") is not None and metric == "exceed":
            row["peak"] = round(float(r["peak"]), 1)
        raw_item = r[f"g{by.index('pollutant')}"] if "pollutant" in by else items[0]
        if r.get("conc") is not None:  # 그 비율이 나온 칸의 측정값(단위와 함께: 물질마다 다르다)
            row["conc"] = f"{round(float(r['conc']), 2):g} {unit_of(raw_item)}"
        if metric == "value" and len(items) > 1:
            row["unit"] = unit_of(raw_item)
        if metric in ("ratio",) and agg in ("latest", "max", "mean", "min") and row["v"] is not None:  # 비율에는 늘 단계를 붙인다(모델이 %를 보고 정하지 않게). 평균의 단계는 최고의 단계와 나란히(그 안의 초과를 가리지 않게)
            if grade_of(round(float(r["v"]), 1)) != grade_of(float(r["v"])):  # 79.96%를 '80.0% 주의'로 보이지 않게
                row["v"] = _pct(r["v"])
            row["grade"] = grade_of(float(r["v"]))  # 반올림 전 값으로(99.996%는 초과가 아니다)
        if also and len(r["hit_items"]) > 1:
            each = sorted(zip(r["hit_items"], r["hit_vals"], strict=True), key=lambda x: (-float(x[1]), x[0]))
            row["hits"] = ", ".join(f"{ITEM_LABEL[i]} {_pct(v):g}%" for i, v in each)
            row.update({f"{i}_pct": _pct(v) for i, v in each if i != raw_item})  # 표에 없는 칸: 답 검사가 물질마다 값을 대조한다(answer_check.index)
        out.append(row)
    if top_n and not timed:
        out = out[: int(top_n)]
    cols = [col(f"g{i}", h) for i, h in enumerate(heads)] + [col("v", vlabel, vunit)]
    if out and "unit" in out[0]:
        cols.append(col("unit", "단위"))
    many = int(total["n_stacks"]) > 1  # 굴뚝이 하나면 어느 굴뚝인지·몇 곳인지 칸은 같은 말의 반복이다
    if out and "who" in out[0] and "stack" not in by and many:  # 굴뚝별 표에는 굴뚝 이름이 이미 있다
        cols.append(col("who", "그 값의 굴뚝"))
    for k, label, u in (("conc", "그때 측정값", None), ("peak", "초과 중 최고 기준 대비", "%"), ("at", AT_LABEL.get((metric, agg), "측정 시각"), None)):
        if any(k in x for x in out):
            cols.append(col(k, label, u))
    if peaks:
        if metric == "value" and agg == "mean":  # 평균 농도 옆에 최고 %만 있으면 둘을 한 짝으로 말한다(12-10)
            cols.append(col("mean_pct", "평균의 기준 대비", "%"))
        cols += [col("top", "기준 대비" if agg == "latest" else "가장 높던 한 칸의 기준 대비", "%"), col("n_over", "초과 칸 수", "칸")]
    if out and "n" in out[0] and "stack" not in by and many:
        cols.append(col("n", "굴뚝 수"))
    if any("grade" in x for x in out):
        cols.append(col("grade", "평균의 단계" if peaks else "단계"))
    if any("hits" in x for x in out):
        cols.append(col("hits", "조건에 든 물질 전부"))
    if peaks:
        cols.append(col("top_grade", "단계" if agg == "latest" else "최고의 단계"))
    names = items_label(items)
    what = f"{names} {METRIC_LABEL.get(metric, metric)} {'그 시각' if then else AGG_LABEL.get(agg, agg)}"
    title = f"{scope.label} {what}" + (f" — {'·'.join(heads)}별" if heads else "")
    summary = {"n_rows": len(out), "n_stacks": int(total["n_stacks"]), "n_ok": int(total["n_ok"]), "n_excluded": int(total["n_bad"]),
               "metric": metric, "agg": agg, "by": by, "sort": sort}
    if metric == "ratio" and (grade or at_least is not None or below is not None):  # 무엇만 봤는지(빈 결과를 거꾸로 읽지 않게)
        summary["condition"] = condition(grade, or_above, at_least, below)[1]
        if not rows and not timed:
            summary.update(n_rows_total=0, **({"n_hit_stacks": 0, "n_hit_sites": 0} if "stack" in by else {}))
    if rows and not timed:  # 40행·상위 N으로 자르기 전 개수('몇 곳'의 답)
        summary["n_rows_total"] = int(rows[0]["n_all"])
        if "stack" in by:
            summary.update(n_hit_stacks=int(rows[0]["n_all_stacks"]), n_hit_sites=int(rows[0]["n_all_sites"]))
    if out and not timed:
        summary["top"] = {**{heads[i]: out[0][f"g{i}"] for i in range(len(by))}, "값": out[0]["v"]}
    notices = [f"허용기준을 {scale:g}배로 바꿨다고 가정한 계산입니다(실제 기준·판정이 아닙니다)."] if scale else []
    if total["n_bad"] and metric != "empty":
        notices.append(f"값이 없는 칸(점검·미수신 등 상태 이상) {int(total['n_bad'])}칸은 0이 아니라 빼고 계산했습니다.")
    if agg == "latest" and not then:
        notices.append("'지금'은 굴뚝·물질마다 기간 안 가장 최근 정상 값이며, 여러 굴뚝을 묶으면 그중 가장 높은 값입니다.")
    if per_stack:
        notices.append(f"굴뚝마다 기준 대비가 가장 {'낮은' if sort == 'low' else '높은'} 물질 한 줄입니다." if metric == "ratio" else "굴뚝마다 가장 앞서는 물질 한 줄입니다.")
    if timed and int(total["n_stacks"]) > 1 and "stack" not in by:
        notices.append(f"시각마다 굴뚝 {int(total['n_stacks'])}곳의 값을 함께 모은 것입니다.")
    if timed and len(rows) and len({tuple(r[f"g{i}"] for i in range(1, len(by))) for r in rows}) >= MAX_SERIES_GROUPS:
        notices.append(f"묶음이 많아 기간 최고가 높은 {MAX_SERIES_GROUPS}개만 추이로 보여 드립니다.")
    meta = Meta(item=items_label(items), period_label=period.label, start=period.start, end=period.end, as_of=as_of)
    if not out:
        notices.insert(0, "조건에 맞는 값이 없습니다.")
    return ToolResult("data", "ok" if out else "empty", title, cols, out, summary, meta, notices=notices)


def spans(rows: list[dict]) -> list[str]:
    """시간 흐름에서 초과가 든 칸이 이어진 구간. 사이에 초과 없는 칸이나 값 없는 칸이 있으면 끊는다(12-10: 중간에 내려온 밤을 '계속 초과'라고 했다).
    평균의 흐름이면 구간마다 평균의 범위도 적는다(모델이 여러 칸에서 최저를 잘못 골랐다)."""
    if any(not hasattr(r["g0"], "hour") and len(str(r["g0"])) < 16 for r in rows):  # 날짜별·시간대별은 그 이름 그대로
        return [str(r["g0"]) for r in rows if r.get("n_over")]
    ts = [r["g0"] if isinstance(r["g0"], datetime) else datetime.fromisoformat(str(r["g0"])) for r in rows]
    step = min((b - a for a, b in pairwise(ts) if b > a), default=None)
    runs: list[list[int]] = []
    for i, r in enumerate(rows):
        if not r.get("n_over"):
            continue
        if runs and runs[-1][1] == i - 1 and ts[i] - ts[i - 1] == step:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    out, f = [], "%m-%d %H시"
    for a, b in runs:
        vs = [r["v"] for r in rows[a : b + 1] if isinstance(r.get("v"), (int, float)) and "top" in r]
        rng = f"(평균 {min(vs):.1f}" + (f"–{max(vs):.1f}" if max(vs) > min(vs) else "") + "%)" if vs else ""
        out.append(f"{ts[a]:{f}}" + (f"–{ts[b]:{f}}" if b > a else "") + rng)
    return out


def by_item(r: ToolResult) -> ToolResult:
    """시간과 물질로 묶은 긴 표 → 시각마다 한 줄, 물질마다 한 칸. 물질별 최고·초과 구간은 summary["by_item"]에 둔다(12-10: 물질을 말하지 않은 추이를 NOx만 보고 다른 물질을 지어냈다)."""
    if r.status != "ok":
        return r
    code = {v: k for k, v in ITEM_LABEL.items()}
    ratio, agg = r.summary["metric"] == "ratio", r.summary["agg"]
    lines: dict[str, list[dict]] = {}
    for x in r.rows:
        lines.setdefault(x["g1"], []).append(x)
    lines = {k: lines[k] for k in ITEM_LABEL.values() if any(x["v"] is not None for x in lines.get(k, []))}
    rows: dict = {}
    for name, xs in lines.items():
        for x in xs:
            rows.setdefault(x["g0"], {"g0": x["g0"]})[f"{code[name]}_v"] = x["v"]
    facts = []
    for name, xs in lines.items():
        seq = [{"g0": x["g0"], "v": x["v"] if ratio else None, **({"top": x["top"], "n_over": x["n_over"]} if "top" in x else {"n_over": int(ratio and agg == "max" and x.get("grade") == "초과")})} for x in xs]
        if not ratio:
            seq = [{k: v for k, v in x.items() if k != "v"} for x in seq]
        tops = [(t, x.get("top_at") or x.get("at")) for x in xs if (t := x.get("top", x["v"] if ratio and agg == "max" else None)) is not None]
        top, at = max(tops, key=lambda t: t[0]) if tops else (None, None)
        facts.append({"code": code[name], "item": name, "top_pct": top, "top_at": at and f"{at:%m-%d %H:%M}", "over": spans(seq) if tops else []})
    word = {"mean": "평균", "max": "최고", "min": "최저"}.get(agg, "")
    r.columns = [next(c for c in r.columns if c["key"] == "g0"), *(col(f"{code[n]}_v", f"{n} {'기준 대비 ' if ratio else ''}{word}".strip(), "%" if ratio else unit_of(code[n])) for n in lines)]
    r.rows = [rows[k] for k in sorted(rows)]
    r.summary = {**r.summary, "by_item": facts, "n_rows": len(rows)}
    r.title = r.title.replace("·물질별", "별")
    return r


AT_LABEL = {("exceed", "count"): "마지막 초과 시각", ("exceed", "longest"): "그 초과의 시작", ("exceed", "new"): "처음 넘은 시각"}


def items_label(items: list[str]) -> str:
    return "측정 물질 전체" if len(items) == len(ALL_ITEMS) else "·".join(ITEM_LABEL[i] for i in items)


def _value_label(metric: str, agg: str, unit: str) -> tuple[str, str | None]:
    if metric == "ratio":
        return (f"기준 대비 {AGG_LABEL.get(agg, agg)}", "%") if agg != "peak_time" else ("가장 높던 시각", None)
    if metric == "value":
        return (f"측정값 {AGG_LABEL.get(agg, agg)}", unit) if agg != "peak_time" else ("가장 높던 시각", None)
    if metric == "exceed":
        return {"any": ("초과한 굴뚝 수", None), "count": ("초과 칸 수", "칸"), "longest": ("가장 오래 이어진 초과", "칸"), "new": ("새로 넘은 굴뚝·물질 수", None)}.get(agg, ("초과 칸 수", "칸"))
    if metric == "empty":
        return {"rate": ("빈 칸 비율", "%"), "longest": ("가장 오래 이어진 빈 칸", "칸")}.get(agg, ("빈 칸 수", "칸"))
    if metric == "change":
        return ("기간 처음→끝 변화", "%p") if agg != "streak" else ("끝까지 계속 오른 묶음 수", None)
    return ("굴뚝 수", None)


def _conc(metric: str, way: str, flt: str) -> str:
    """비율 조회면 그 비율이 나온 칸의 측정값도."""
    return f", (array_agg(m.value ORDER BY m.ratio_pct {way} NULLS LAST, m.measured_at){flt})[1] AS conc" if metric == "ratio" else ""


def _value_sql(metric: str, agg: str, empty_reason: str | None, period: Period, items: list[str], on_raw: str) -> tuple:
    """→ (값 식 'AS v' 포함, 더할 CTE, FROM 대상). 묶기 식은 st·m 칸을 쓴다(더한 CTE도 st·m 이름으로 낸다)."""
    col_ = "m.ratio_pct" if metric in ("ratio", "grade", "exceed", "change") else "m.value"
    if metric in ("ratio", "value"):
        if agg == "latest":  # 굴뚝·물질마다 가장 최근 정상 값 → 묶음 안 최고와 그 굴뚝
            cte = """, lt AS (SELECT DISTINCT ON (m.stack_key, m.item) m.* FROM m WHERE m.status_code = 0 AND m.value IS NOT NULL ORDER BY m.stack_key, m.item, m.measured_at DESC)"""
            src = "lt m JOIN st ON st.stack_key = m.stack_key"
            return (f"max({col_}) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY {col_} DESC NULLS LAST))[1] AS who, "
                    f"(array_agg(m.measured_at ORDER BY {col_} DESC NULLS LAST))[1] AS at{_conc(metric, 'DESC', '')}, count(DISTINCT m.stack_key) AS n", cte, src)
        src = "m JOIN st ON st.stack_key = m.stack_key"
        fn = {"mean": f"avg({col_})", "max": f"max({col_})", "min": f"min({col_})", "median": f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {col_})",
              "stddev": f"stddev_samp({col_})", "series": f"max({col_})"}.get(agg)
        if agg == "peak_time":
            return (f"(array_agg(m.measured_at ORDER BY {col_} DESC NULLS LAST, m.measured_at) FILTER (WHERE {_VALID}))[1] AS v, max({col_}) FILTER (WHERE {_VALID}) AS peak", "", src)
        if fn is None:
            raise ComposeError(f"{METRIC_LABEL[metric]}는 지금·평균·최고·최저·중앙값·표준편차·추이·가장 높던 시각으로 볼 수 있습니다.")
        way = {"max": "DESC", "min": "ASC"}.get(agg)
        flt = f" FILTER (WHERE {_VALID})"
        who = (f", (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY {col_} {way} NULLS LAST, m.measured_at){flt})[1] AS who"
               f", (array_agg(m.measured_at ORDER BY {col_} {way} NULLS LAST, m.measured_at){flt})[1] AS at{_conc(metric, way, flt)}") if way else ""
        return (f"{fn} FILTER (WHERE {_VALID}) AS v{who}, count(DISTINCT m.stack_key) AS n", "", src)
    if metric == "exceed":
        src = "m JOIN st ON st.stack_key = m.stack_key"
        ex = f"({_VALID} AND m.ratio_pct {EXCEED_SQL})"
        if agg in ("count", "latest", ""):
            return (f"count(*) FILTER (WHERE {ex}) AS v, max(m.ratio_pct) FILTER (WHERE {ex}) AS peak, max(m.measured_at) FILTER (WHERE {ex}) AS at, count(DISTINCT m.stack_key) AS n", "", src)
        if agg == "new":
            cte = f""", fx AS (SELECT m.stack_key, m.item, min(m.measured_at) AS measured_at, max(m.ratio_pct) AS peak FROM m WHERE {ex} GROUP BY m.stack_key, m.item),
                   nw AS (SELECT fx.* FROM fx WHERE NOT coalesce((SELECT p.ratio_pct {EXCEED_SQL} FROM obs.v_valid_measurement p
                          WHERE p.stack_key = fx.stack_key COLLATE "default" AND p.item = fx.item AND p.ratio_pct IS NOT NULL AND p.measured_at < %s AND p.measured_at >= %s
                          ORDER BY p.measured_at DESC LIMIT 1), false))"""
            return ("count(*) AS v, max(m.peak) AS peak, min(m.measured_at) AS at", cte, "nw m JOIN st ON st.stack_key = m.stack_key", [period.start, period.start - timedelta(days=1)])
        if agg == "any":
            return (f"count(DISTINCT m.stack_key) FILTER (WHERE {ex}) AS v, count(DISTINCT m.stack_key) AS n", "", src)
        if agg == "longest":  # 이어진 초과 칸(섬): 시각 − 순번×30분이 같으면 한 덩어리
            cte = f""", ex AS (SELECT m.*, m.measured_at - (row_number() OVER (PARTITION BY m.stack_key, m.item ORDER BY m.measured_at)) * interval '30 minutes' AS run
                             FROM m WHERE {ex}),
                   runs AS (SELECT stack_key, item, run, count(*) AS len, min(measured_at) AS measured_at FROM ex GROUP BY stack_key, item, run)"""
            return ("max(m.len) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY m.len DESC, m.measured_at))[1] AS who, (array_agg(m.measured_at ORDER BY m.len DESC, m.measured_at))[1] AS at", cte, "runs m JOIN st ON st.stack_key = m.stack_key")
        raise ComposeError("초과는 칸 수(count)·초과한 굴뚝 수(any)·가장 오래(longest)로 볼 수 있습니다. 새로 넘은 곳은 묶지 않은 목록으로 봅니다.")
    if metric == "empty":
        slots = max(period.slots, 0)
        bad = f"m.status_code IN ({','.join(map(str, REASONS[empty_reason][0]))})" if empty_reason in REASONS else None
        # 기대하는 굴뚝·물질: 기간 안이나 그 앞 7일에 한 번이라도 보낸 것(기간 내내 끊긴 굴뚝이 빠지지 않게)
        pairs = f""", pr AS (SELECT DISTINCT st.stack_key, o.item FROM obs.measurement_30m o JOIN st ON {on_raw}
                            WHERE o.item IN (SELECT unnest(%s::text[])) AND o.measured_at >= %s AND o.measured_at < %s)"""
        seen = [items, min(period.start, period.end - timedelta(days=7)), period.end]
        left = f"""{pairs}, em AS (SELECT pr.stack_key, pr.item, NULL::timestamp AS measured_at, {slots} - count(m.stack_key) FILTER (WHERE {_VALID}) AS len
                                  FROM pr LEFT JOIN m ON m.stack_key = pr.stack_key AND m.item = pr.item GROUP BY pr.stack_key, pr.item)"""
        if agg == "longest":  # 정상 값 사이의 가장 긴 빈 구간(기간 앞·뒤 포함). 정상 값이 하나도 없으면 기간 전체
            cte = f"""{pairs}, ok AS (SELECT m.stack_key, m.item, m.measured_at,
                                    lag(m.measured_at) OVER (PARTITION BY m.stack_key, m.item ORDER BY m.measured_at) AS prev,
                                    lead(m.measured_at) OVER (PARTITION BY m.stack_key, m.item ORDER BY m.measured_at) AS nxt FROM m WHERE {_VALID}),
                   gl AS (SELECT stack_key, item, greatest(extract(epoch FROM measured_at - coalesce(prev + interval '30 minutes', %s::timestamp)),
                                    CASE WHEN nxt IS NULL THEN extract(epoch FROM %s::timestamp - (measured_at + interval '30 minutes')) ELSE 0 END) / 1800 AS len FROM ok),
                   lg AS (SELECT stack_key, item, max(len) AS len, NULL::timestamp AS measured_at FROM gl GROUP BY 1, 2
                          UNION ALL SELECT p.stack_key, p.item, {slots}, NULL::timestamp FROM pr p
                          WHERE NOT EXISTS (SELECT 1 FROM ok o WHERE o.stack_key = p.stack_key AND o.item = p.item))"""
            return ("max(m.len) AS v, (array_agg(st.display_name || ' 굴뚝 ' || st.stack_code ORDER BY m.len DESC))[1] AS who", cte,
                    "lg m JOIN st ON st.stack_key = m.stack_key", [*seen, period.start, period.end])
        if agg == "rate":
            return (f"round(100.0 * sum(m.len) / nullif(count(*) * {slots}, 0), 1) AS v, count(DISTINCT m.stack_key) AS n", left, "em m JOIN st ON st.stack_key = m.stack_key", seen)
        if bad:
            return (f"count(*) FILTER (WHERE {bad}) AS v, count(DISTINCT m.stack_key) AS n", "", "m JOIN st ON st.stack_key = m.stack_key")
        return ("sum(m.len) AS v, count(DISTINCT m.stack_key) AS n", left, "em m JOIN st ON st.stack_key = m.stack_key", seen)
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
            as_of: datetime | None, grade: str | None, or_above: bool, stage_count: bool = False) -> ToolResult:
    """단계: 굴뚝·물질마다 지금(기간 안 가장 최근 정상 값)의 단계 → 묶음별 단계 수, 또는 그 단계(이상) 굴뚝 목록."""
    rows = db.query(f"""{base}, lt AS (SELECT DISTINCT ON (m.stack_key, m.item) m.* FROM m WHERE {_VALID} ORDER BY m.stack_key, m.item, m.measured_at DESC)
        SELECT {", ".join(f"{d} AS g{i}" for i, d in enumerate(dims_sql)) + ", " if dims_sql else ""}st.display_name || ' 굴뚝 ' || st.stack_code AS who, m.stack_key, st.site_id, m.item, m.ratio_pct, m.measured_at
        FROM lt m JOIN st ON st.stack_key = m.stack_key""", args)
    names = [g[0] for g in sorted(GRADES, key=lambda g: g[1])]

    def keep(r: float) -> bool:
        k = GRADE_RANK[grade_of(r)]
        return k >= GRADE_RANK["주의"] if not grade else (k >= GRADE_RANK[grade] if or_above else k == GRADE_RANK[grade])

    meta = Meta(item=items_label(items), period_label=period.label, start=period.start, end=period.end, as_of=as_of)
    if stage_count:
        return _stage_counts(db, base, args, rows, by, dims_sql, heads, scope, period, meta, [*names])
    if not by or by == ["pollutant"]:  # 목록: 그 단계(이상)인 굴뚝
        hits = sorted((r for r in rows if r["ratio_pct"] is not None and keep(float(r["ratio_pct"]))),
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
                      {"n_groups": len(out), "n_stacks": len(rows)}, meta, notices=["단계는 굴뚝·물질마다 기간 안 가장 최근 정상 값으로 정합니다(주의 70% 이상·경고 80% 이상·위험 90% 이상·초과 100% 이상)."])


def _stage_counts(db: Db, base: str, args: list, rows: list[dict], by: list[str], dims_sql: list[str], heads: list[str], scope: Scope, period: Period, meta: Meta,
                  names: list[str]) -> ToolResult:
    """단계별 굴뚝 수: 굴뚝마다 물질 중 가장 높은 단계 하나. 최신 정상 값이 없는 굴뚝은 '값 없음'으로 센다(정상이 아니다)."""
    if any(b not in ("site", "sido", "sigungu") for b in by):
        raise ComposeError("단계별 굴뚝 수는 전체·사업장별·시도별·시군구별로 셉니다.")
    worst: dict[str, float] = {}
    for r in rows:
        if r["ratio_pct"] is not None:
            worst[r["stack_key"]] = max(worst.get(r["stack_key"], float("-inf")), float(r["ratio_pct"]))
    dims = ", ".join(f"{d} AS g{i}" for i, d in enumerate(dims_sql))
    groups: dict[tuple, dict] = {}
    every = db.query(f"{base} SELECT st.stack_key{', ' + dims if dims else ''} FROM st", args)
    for r in every:
        g = groups.setdefault(tuple(r[f"g{i}"] for i in range(len(by))), {**{n: 0 for n in reversed(names)}, "정상": 0, "값 없음": 0})
        g[grade_of(worst[r["stack_key"]]) if r["stack_key"] in worst else "값 없음"] += 1
    out = [{**{f"g{i}": k[i] for i in range(len(by))}, **{f"n_{n}": c for n, c in g.items()}, "n_total": sum(g.values())}
           for k, g in sorted(groups.items(), key=lambda kv: (tuple(-kv[1][n] for n in reversed(names)), kv[0]))]
    cols = [col(f"g{i}", h) for i, h in enumerate(heads)] + [col(f"n_{n}", f"{n}(굴뚝 수)") for n in (*reversed(names), "정상", "값 없음")] + [col("n_total", "전체 굴뚝 수")]
    return ToolResult("data", "ok" if out else "empty", f"{scope.label} 단계별 굴뚝 수" + (f" — {'·'.join(heads)}별" if heads else ""), cols, out[:MAX_ROWS],
                      {"n_stacks": len(every), "n_rows_total": len(out), "stage_count": True}, meta,
                      notices=["굴뚝마다 가장 최근 정상 값의 물질 중 가장 높은 단계 하나로 셌습니다(주의 70% 이상·경고 80% 이상·위험 90% 이상·초과 100% 이상)."])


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
