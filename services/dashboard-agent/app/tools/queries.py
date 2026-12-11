"""조회 도구. 모두 읽기 전용이고, 구조화된 ToolResult만 돌려준다(문장은 render.py).

규칙(코드로 지킨다):
- 물질·집계·방향은 허용 목록만 받는다. 사용자 말은 바인딩 인자로만 SQL에 들어간다.
- "유효한 값"은 의미 뷰 obs.v_valid_measurement(상태 코드 0)만 쓴다. 상태 행은 0으로 채우지 않고 세어서 알린다.
- 초과(비율 ≥ 100)·근접(비율 ≥ 기준 %, < 100)은 core의 정의를 쓴다(12-10). 허용기준은 자료에 실린 값이고 법적 판정이 아니다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.tools.core import (
    ALL_ITEMS,
    EXCEED_SQL,
    ITEM_LABEL,
    SLOT,
    Db,
    Meta,
    Period,
    Scope,
    ToolResult,
    col,
    find_sites,
    is_exceed,
    stack_label,
    unit_of,
)

MEASURES = {"mean": "avg", "max": "max", "min": "min"}
DIRECTIONS = {"high": "DESC", "low": "ASC"}
METRICS = {"value": "v.value", "ratio": "v.ratio_pct"}
MAX_ROWS = 40
MAX_SITES_VIEW = 10  # 사업장 보기에 한 번에 이어 붙이는 사업장 수(12-06)
EXTREME_NOTE = "극단값(기준의 200% 초과)이 섞인 굴뚝이 있습니다. 측정기 이상일 수 있어 값을 그대로 믿기 전에 확인해 주십시오."
FROM_VALID = (
    "FROM obs.v_valid_measurement v "
    "JOIN ref.v_stack s ON s.stack_key = v.stack_key "
    "JOIN ref.site si ON si.site_id = s.site_id"
)


def _check_item(item: str) -> None:
    if item not in ALL_ITEMS:  # 실측은 7종(12-10). AI 판정·예측만 core.ITEMS 2종
        raise ValueError(f"지원하지 않는 물질입니다: {item}")


def _meta(item: str | None, period: Period | None, as_of: datetime | None) -> Meta:
    return Meta(
        item=ITEM_LABEL.get(item or "", item),
        period_label=period.label if period else None,
        start=period.start if period else None,
        end=period.end if period else None,
        as_of=as_of,
    )


def _round(v: float | None, n: int = 2) -> float | None:
    return None if v is None else round(float(v), n)


# ── 한 굴뚝의 값 ──────────────────────────────────────────────
def stack_value(db: Db, scope: Scope, item: str, period: Period, measure: str, as_of: datetime | None) -> ToolResult:
    """measure: last 최신 값 · mean·max·min · median 중앙값 · stddev 표준편차 · ratio 기준 대비 % · peak_time 가장 높았던 시각"""
    _check_item(item)
    if scope.kind != "stack":
        raise ValueError("굴뚝 하나를 정해야 합니다.")
    meta = _meta(item, period, as_of)
    p = [scope.stack_key, item, period.start, period.end]
    agg = db.query(
        """
        SELECT count(*) AS n_rows,
               count(*) FILTER (WHERE status_code = 0 AND value IS NOT NULL) AS n_used,
               count(*) FILTER (WHERE status_code <> 0) AS n_excluded,
               avg(value) FILTER (WHERE status_code = 0) AS mean, max(value) FILTER (WHERE status_code = 0) AS max,
               min(value) FILTER (WHERE status_code = 0) AS min,
               stddev_samp(value) FILTER (WHERE status_code = 0) AS stddev,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY value) FILTER (WHERE status_code = 0) AS median,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY ratio_pct) FILTER (WHERE status_code = 0) AS median_ratio,
               max(ratio_pct) FILTER (WHERE status_code = 0) AS max_ratio, avg(ratio_pct) FILTER (WHERE status_code = 0) AS mean_ratio,
               max(limit_value) FILTER (WHERE status_code = 0) AS limit_value
        FROM obs.measurement_30m
        WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s
        """,
        p,
    )[0]
    n_used, n_rows = int(agg["n_used"]), int(agg["n_rows"])
    counts = {"n_used": n_used, "n_excluded": int(agg["n_excluded"]), "n_missing": max(period.slots - n_rows, 0)}
    title = stack_label(db, scope.stack_key or "")
    if n_used == 0:
        reasons = db.query(
            """
            SELECT c.display_ko AS reason, count(*) AS n FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
            WHERE m.stack_key = %s AND m.item = %s AND m.measured_at >= %s AND m.measured_at < %s AND m.status_code <> 0
            GROUP BY 1 ORDER BY n DESC
            """,
            p,
        )
        r = ToolResult("stack_value", "empty", title, meta=meta, summary={**counts, "measure": measure, "excluded_reasons": reasons})
        r.notices.append("이 기간에는 정상 숫자 관측이 없어 값을 계산하지 못했습니다.")
        return r
    summary: dict = {**counts, "measure": measure, "limit_value": _round(agg["limit_value"])}
    if measure == "last":
        row = db.query(
            """
            SELECT value, ratio_pct, limit_value, measured_at FROM obs.v_valid_measurement
            WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s AND value IS NOT NULL
            ORDER BY measured_at DESC LIMIT 1
            """,
            p,
        )[0]
        summary.update(value=_round(row["value"]), ratio_pct=_round(row["ratio_pct"], 1), limit_value=_round(row["limit_value"]), at=row["measured_at"], over=is_exceed(row["ratio_pct"]))
    elif measure in MEASURES:
        raw = agg[f"{measure}_ratio"] if measure != "min" else None
        summary.update(value=_round(agg[measure]), ratio_pct=_round(raw, 1), over=is_exceed(raw))
    elif measure == "median":  # 중앙값(2026-12-05)
        summary.update(value=_round(agg["median"]), ratio_pct=_round(agg["median_ratio"], 1), over=is_exceed(agg["median_ratio"]))
    elif measure == "stddev":  # 표준편차: 정상 값이 2건 이상일 때만(1건이면 계산하지 않는다)
        summary.update(value=_round(agg["stddev"]), ratio_pct=None, mean=_round(agg["mean"]))
    elif measure == "ratio":
        summary.update(max_ratio_pct=_round(agg["max_ratio"], 1), mean_ratio_pct=_round(agg["mean_ratio"], 1), value=_round(agg["max_ratio"], 1))
    elif measure == "peak_time":
        row = db.query(
            """
            SELECT value, ratio_pct, measured_at FROM obs.v_valid_measurement
            WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s AND value IS NOT NULL
            ORDER BY value DESC, measured_at LIMIT 1
            """,
            p,
        )[0]
        ties = db.query(
            "SELECT count(*) AS n FROM obs.v_valid_measurement WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s AND value = %s",
            [*p, row["value"]],
        )[0]["n"]
        summary.update(value=_round(row["value"]), ratio_pct=_round(row["ratio_pct"], 1), at=row["measured_at"], n_same=int(ties), over=is_exceed(row["ratio_pct"]))
    else:
        raise ValueError(f"지원하지 않는 보기입니다: {measure}")
    r = ToolResult("stack_value", "ok", title, meta=meta, summary=summary)
    if counts["n_excluded"]:
        r.notices.append(f"상태 행 {counts['n_excluded']}건은 계산에서 뺐습니다.")
    return r


# ── 조건에 맞는 굴뚝 목록(초과·근접) ──────────────────────────
def list_by_condition(
    db: Db, scope: Scope, item: str, period: Period, condition: str, threshold: float, as_of: datetime | None, limit: int = MAX_ROWS
) -> ToolResult:
    """condition: exceed(비율 ≥ 100) · near(비율 ≥ threshold, < 100)"""
    _check_item(item)
    if condition not in ("exceed", "near"):
        raise ValueError(f"지원하지 않는 조건입니다: {condition}")
    limit = max(1, min(int(limit), MAX_ROWS))
    where, sp = scope.sql()
    low = 100.0 if condition == "exceed" else float(threshold)
    op = ">" if condition == "exceed" else ">="
    high = None if condition == "exceed" else 100.0
    base = [item, period.start, period.end, *sp]
    latest = period.id == "latest"
    if latest:
        # '지금': 굴뚝마다 기간(가장 최근 한 칸, core.LATEST_LABEL) 안의 정상 값 하나로 가른다(signal·화면 첫 카드 숫자와 같은 정의).
        # 기간 중 한 번이라도 넘은 곳은 '오늘'·'최근 24시간' 같은 기간으로 본다(아래 max 갈래).
        cond = f"lv.ratio_pct {op} %s" + (" AND lv.ratio_pct <= %s" if high is not None else "")
        cond_params = [low] + ([high] if high is not None else [])
        inner = f"""
            WITH lv AS (
              SELECT DISTINCT ON (v.stack_key) v.stack_key, v.ratio_pct, v.value, v.limit_value, v.measured_at, v.is_extreme
              FROM obs.v_valid_measurement v
              WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL
              ORDER BY v.stack_key, v.measured_at DESC
            )
            SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu,
                   lv.ratio_pct AS max_ratio, lv.value AS max_value, lv.limit_value AS limit_value,
                   1 AS n_slots, 1 AS n_used, CASE WHEN lv.is_extreme THEN 1 ELSE 0 END AS n_extreme,
                   lv.measured_at AS first_at, lv.measured_at AS last_at
            FROM lv JOIN ref.v_stack s ON s.stack_key = lv.stack_key JOIN ref.site si ON si.site_id = s.site_id
            WHERE {where} AND {cond}
        """
        params = [item, period.start, period.end, *sp, *cond_params]
        order = "ORDER BY max_ratio DESC, stack_key"
    else:
        having = f"max(v.ratio_pct) {op} %s" + (" AND max(v.ratio_pct) <= %s" if high is not None else "")
        having_params = [low] + ([high] if high is not None else [])
        inner = f"""
            SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu,
                   max(v.ratio_pct) AS max_ratio, max(v.value) AS max_value, max(v.limit_value) AS limit_value,
                   count(*) FILTER (WHERE v.ratio_pct {op} %s) AS n_slots, count(*) AS n_used, count(*) FILTER (WHERE v.is_extreme) AS n_extreme,
                   min(v.measured_at) FILTER (WHERE v.ratio_pct {op} %s) AS first_at,
                   max(v.measured_at) FILTER (WHERE v.ratio_pct {op} %s) AS last_at
            {FROM_VALID}
            WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where}
            GROUP BY s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu
            HAVING {having}
        """
        params = [low, low, low, *base, *having_params]
        order = "ORDER BY max_ratio DESC, stack_key"
    rows = db.query(f"SELECT * FROM ({inner}) x {order} LIMIT %s", [*params, limit + 1])
    cnt = db.query(f"SELECT count(*) AS n, count(DISTINCT site_id) AS n_sites FROM ({inner}) x", params)[0]  # 잘라 보여도 전체 몇 곳인지 말한다
    n_matched, n_sites = int(cnt["n"]), int(cnt["n_sites"])  # 굴뚝 수와 사업장 수를 함께(12-07: 화면 카드는 사업장 단위로 센다)
    n_rep = db.query(
        f"SELECT count(DISTINCT s.stack_key) AS n {FROM_VALID} WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where}",
        base,
    )[0]["n"]
    limited = len(rows) > limit
    rows = rows[:limit]
    meta = _meta(item, period, as_of)
    out_rows = [
        {
            "rank": i,
            "subject": f"{r['display_name']} 굴뚝 {r['stack_code']}",
            "site_id": r["site_id"],
            "stack_key": r["stack_key"],
            "region": " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x),
            "sido": r["region_sido"],  # 꼬리물기가 '가장 심한 곳이 있는 지역'으로 좁힐 때 쓴다(지역 범위는 시도 이름으로 찾는다)
            "max_ratio_pct": _round(r["max_ratio"], 1),
            "max_value": _round(r["max_value"]),
            "limit_value": _round(r["limit_value"]),
            "n_slots": int(r["n_slots"]),
            "extreme": int(r["n_extreme"]) > 0,
            "first_at": r["first_at"],
            "last_at": r["last_at"],
        }
        for i, r in enumerate(rows, start=1)
    ]
    if latest:  # 가장 최근 값 하나: 최대·칸 수·처음/마지막 대신 그 값과 측정 시각
        columns = [
            col("rank", "순위"), col("subject", "굴뚝"), col("max_ratio_pct", "기준 대비(최근 값)", "%"), col("max_value", "최근 값", unit_of(item)),
            col("limit_value", "허용기준", unit_of(item)), col("last_at", "측정 시각"), col("extreme", "극단값"),
        ]
    else:
        columns = [
            col("rank", "순위"), col("subject", "굴뚝"), col("max_ratio_pct", "기준 대비 최대", "%"), col("max_value", "최대값", unit_of(item)),
            col("limit_value", "허용기준", unit_of(item)), col("n_slots", "넘은 칸 수"), col("first_at", "처음"), col("last_at", "마지막"), col("extreme", "극단값"),
        ]
    status = "empty" if int(n_rep) == 0 else "ok"
    r = ToolResult(
        "list_by_condition", status, f"{scope.label} {ITEM_LABEL[item]} {'허용기준 초과' if condition == 'exceed' else f'기준 {int(low)}% 이상 근접'} 굴뚝",
        columns, out_rows, {"condition": condition, "threshold": low, "n_listed": len(out_rows), "n_matched": n_matched, "n_sites": n_sites, "n_reporting": int(n_rep), "limited": limited, "limit": limit,
         "basis": "latest" if latest else "max"}, meta,
    )
    if status == "empty":
        r.notices.append("이 범위·기간에는 정상 숫자 관측이 있는 굴뚝이 없습니다.")
    if limited:
        r.notices.append(f"해당하는 굴뚝 {n_matched}곳 중 비율이 높은 {limit}곳만 보여 드립니다.")
    if any(x["extreme"] for x in out_rows):
        r.notices.append(EXTREME_NOTE)
    return r


# ── 순위 ──────────────────────────────────────────────────────
def rank_stacks(
    db: Db, scope: Scope, item: str, period: Period, measure: str, metric: str, direction: str, top_n: int, as_of: datetime | None
) -> ToolResult:
    _check_item(item)
    if (measure not in MEASURES and measure != "last") or direction not in DIRECTIONS or metric not in METRICS:
        raise ValueError("지원하지 않는 집계·방향·지표입니다.")
    top_n = max(1, min(int(top_n), MAX_ROWS))
    where, sp = scope.sql()
    if measure == "last":  # 굴뚝마다 기간 안 마지막 정상 값(12-07: '지금 가장 높은 곳')
        rows = db.query(
            f"""
            WITH lastv AS (
              SELECT DISTINCT ON (s.stack_key) s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu,
                     {METRICS[metric]} AS score, v.value AS ppm, v.limit_value, v.is_extreme, v.measured_at
              {FROM_VALID}
              WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where} AND {METRICS[metric]} IS NOT NULL
              ORDER BY s.stack_key, v.measured_at DESC
            )
            SELECT *, 1 AS n_used, CASE WHEN is_extreme THEN 1 ELSE 0 END AS n_extreme FROM lastv
            ORDER BY score {DIRECTIONS[direction]}, stack_key LIMIT %s
            """,
            [item, period.start, period.end, *sp, top_n],
        )
        return _rank_result(rows, scope, item, period, measure, metric, direction, top_n, as_of)
    agg = f"{MEASURES[measure]}({METRICS[metric]})"
    rows = db.query(
        f"""
        SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu,
               {agg} AS score, {MEASURES[measure]}(v.value) AS ppm, count(*) AS n_used, max(v.limit_value) AS limit_value, count(*) FILTER (WHERE v.is_extreme) AS n_extreme
        {FROM_VALID}
        WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where} AND {METRICS[metric]} IS NOT NULL
        GROUP BY s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu
        ORDER BY {agg} {DIRECTIONS[direction]}, s.stack_key
        LIMIT %s
        """,
        [item, period.start, period.end, *sp, top_n],
    )
    return _rank_result(rows, scope, item, period, measure, metric, direction, top_n, as_of)


def _rank_result(rows: list[dict], scope: Scope, item: str, period: Period, measure: str, metric: str, direction: str, top_n: int, as_of: datetime | None) -> ToolResult:
    unit = "%" if metric == "ratio" else unit_of(item)
    meta = _meta(item, period, as_of)
    out = [
        {
            "rank": i,
            "subject": f"{r['display_name']} 굴뚝 {r['stack_code']}",
            "site_id": r["site_id"],
            "stack_key": r["stack_key"],
            "region": " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x),
            "score": _round(r["score"], 1 if metric == "ratio" else 2),
            **({"ppm": _round(r["ppm"])} if metric == "ratio" else {}),  # 기준 대비 % 순에도 측정값을 함께(12-07)
            "n_used": int(r["n_used"]),
            "limit_value": _round(r["limit_value"]),
            "extreme": int(r["n_extreme"]) > 0,
            **({"at": r["measured_at"]} if measure == "last" else {}),
        }
        for i, r in enumerate(rows, start=1)
    ]
    word = {"max": "최댓값", "mean": "평균", "min": "최솟값", "last": "지금 값"}[measure]
    what = "기준 대비 " if metric == "ratio" else ""
    res = ToolResult(
        "rank_stacks", "ok" if out else "empty",
        f"{scope.label} {ITEM_LABEL[item]} {what}{word} {'높은' if direction == 'high' else '낮은'} 순서",
        [col("rank", "순위"), col("subject", "굴뚝"), col("score", f"{what}{word}", unit), *([col("ppm", f"{word} 측정값", unit_of(item))] if metric == "ratio" else []),
         *([col("at", "측정 시각")] if measure == "last" else [col("n_used", "사용 건수")]), col("limit_value", "허용기준", unit_of(item)), col("extreme", "극단값")],
        out, {"measure": measure, "metric": metric, "direction": direction, "top_n": top_n, "unit": unit}, meta,
    )
    if not out:
        res.notices.append("이 범위·기간에는 정상 숫자 관측이 있는 굴뚝이 없어 순위를 만들지 못했습니다.")
    if any(x["extreme"] for x in out):
        res.notices.append(EXTREME_NOTE)
    return res


# ── 사업장의 굴뚝 전부 ────────────────────────────────────────
def site_stacks(db: Db, scope: Scope, item: str, period: Period, measure: str, as_of: datetime | None) -> ToolResult:
    _check_item(item)
    if scope.kind not in ("site", "sites") or not scope.site_ids or measure not in MEASURES:
        raise ValueError("사업장과 집계를 정해야 합니다.")
    ids = list(scope.site_ids)[:MAX_SITES_VIEW]  # 여러 사업장(12-06 결정): 사업장별 굴뚝을 한 표로 이어 붙인다
    many = len(scope.site_ids) > 1
    rows = db.query(
        f"""
        SELECT s.stack_key, s.stack_code, si.display_name AS site_name, {MEASURES[measure]}(v.value) AS value, max(v.ratio_pct) AS max_ratio,
               count(v.value) AS n_used, max(v.limit_value) AS limit_value
        FROM ref.v_stack s
        JOIN ref.site si ON si.site_id = s.site_id
        LEFT JOIN obs.v_valid_measurement v ON v.stack_key = s.stack_key AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s
        WHERE s.site_id = ANY(%s)
        GROUP BY s.stack_key, s.stack_code, si.display_name
        ORDER BY si.display_name, s.stack_code
        """,
        [item, period.start, period.end, ids],
    )
    word = {"max": "최댓값", "mean": "평균", "min": "최솟값"}[measure]
    out = [
        {
            "subject": f"{r['site_name']} 굴뚝 {r['stack_code']}" if many else f"굴뚝 {r['stack_code']}",
            "stack_key": r["stack_key"],
            "value": _round(r["value"]),
            "max_ratio_pct": _round(r["max_ratio"], 1),
            "n_used": int(r["n_used"]),
            "limit_value": _round(r["limit_value"]),
            "note": "" if int(r["n_used"]) else "정상 관측 없음",
        }
        for r in rows
    ]
    res = ToolResult(
        "site_stacks", "ok" if out else "empty", f"{scope.label} {ITEM_LABEL[item]} 굴뚝별 {word}",
        [col("subject", "굴뚝"), col("value", word, unit_of(item)), col("max_ratio_pct", "기준 대비 최대", "%"), col("n_used", "사용 건수"), col("limit_value", "허용기준", unit_of(item)), col("note", "비고")],
        out, {"measure": measure, "n_stacks": len(out)}, _meta(item, period, as_of),
    )
    if not out:
        res.notices.append("이 사업장에 연결된 굴뚝이 없습니다.")
    if len(scope.site_ids) > MAX_SITES_VIEW:
        res.notices.append(f"맞는 사업장 {len(scope.site_ids)}곳 중 이름이 가장 잘 맞는 {MAX_SITES_VIEW}곳만 보여 드립니다. 사업장 이름을 더 적어 주시면 좁혀 봅니다.")
    return res


# ── 찾기 ──────────────────────────────────────────────────────
def find(db: Db, query: str) -> ToolResult:
    sites = find_sites(db, query, limit=MAX_ROWS)
    rows = [
        {"site_id": s["site_id"], "name": s["display_name"], "region": " ".join(x for x in (s["region_sido"], s["region_sigungu"]) if x), "stacks": ", ".join(s["stack_codes"] or [])}
        for s in sites
    ]
    return ToolResult(
        "find", "ok" if rows else "empty", f"'{query}'에 맞는 사업장",
        [col("name", "사업장"), col("region", "지역"), col("stacks", "굴뚝 번호")], rows, {"n_found": len(rows)}, Meta(),
        notices=[] if rows else ["맞는 사업장을 찾지 못했습니다. 이름의 일부만 입력해도 찾습니다."],
    )


# ── 사업장 정보 ───────────────────────────────────────────────
def site_info(db: Db, scope: Scope) -> ToolResult:
    """사업장 하나의 정보: 지역·주소·굴뚝 수와 굴뚝별 허용기준(자료에 실린 가장 최근 값)."""
    if scope.kind == "stack":  # 굴뚝을 가리켜 물어도 그 사업장의 정보다(12-10: '그중 두 번째 굴뚝은 어느 지역이야?')
        own = db.query("SELECT site_id FROM ref.v_stack WHERE stack_key = %s", [scope.stack_key])
        scope = Scope("site", scope.label, site_ids=[r["site_id"] for r in own], stack_key=scope.stack_key)
    if scope.kind != "site" or not scope.site_ids:
        raise ValueError("사업장 하나를 정해야 합니다.")
    site_id = scope.site_ids[0]
    site = db.query("SELECT display_name, region_sido, region_sigungu, address FROM ref.site WHERE site_id = %s", [site_id])
    if not site:
        return ToolResult("site_info", "empty", scope.label + " 사업장 정보", notices=["사업장 정보를 찾지 못했습니다."])
    s = site[0]
    stacks = db.query("SELECT stack_key, stack_code FROM ref.v_stack WHERE site_id = %s ORDER BY stack_code", [site_id])
    limits: dict[tuple[str, str], float] = {}
    if stacks:
        for r in db.query(
            """
            SELECT DISTINCT ON (stack_key, item) stack_key, item, limit_value FROM obs.measurement_30m
            WHERE stack_key = ANY(%s) AND limit_value IS NOT NULL ORDER BY stack_key, item, measured_at DESC
            """,
            [[x["stack_key"] for x in stacks]],
        ):
            limits[(r["stack_key"], r["item"])] = r["limit_value"]
    from app.tools.core import site_screen_codes

    screen = {k: c for c, k in site_screen_codes(db, site_id)}  # 겹치는 번호는 '1-2'(화면과 같다)
    shown = [i for i in ALL_ITEMS if i in ("nox", "sox") or any(k[1] == i for k in limits)]  # NOx·SOx 칸은 늘, 나머지는 재는 물질만(12-10)
    rows = [{"stack": f"굴뚝 {screen.get(x['stack_key'], x['stack_code'])}", "stack_key": x["stack_key"], **{f"{i}_limit": limits.get((x["stack_key"], i)) for i in shown}} for x in stacks]
    rows.sort(key=lambda r: r["stack_key"] != scope.stack_key)  # 가리킨 굴뚝이 있으면 맨 앞(나머지 순서는 그대로)
    region = " ".join(v for v in (s["region_sido"], s["region_sigungu"]) if v)
    notices = [] if s["address"] else ["이 사업장의 주소는 아직 자료에 없습니다."]
    return ToolResult(
        "site_info", "ok", f"{s['display_name']} 사업장 정보",
        [col("stack", "굴뚝"), *(col(f"{i}_limit", f"{ITEM_LABEL[i]} 허용기준", unit_of(i)) for i in shown)], rows,
        {"name": s["display_name"], "region": region or None, "address": s["address"], "n_stacks": len(stacks)}, Meta(), notices=notices,
    )


# ── 신호등(정상·근접·초과·자료 없음) ──────────────────────────
NEAR_PCT = 90.0  # 근접 기준(%). 초과(100%)와 섞지 않는다


GROUP_BY = ("status", "sido", "sigungu", "site", "stack")


def signal(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None, tool: str = "signal", near_pct: float = NEAR_PCT, group_by: str = "status",
           min_stacks: int | None = None) -> ToolResult:
    """범위의 굴뚝을 초과(비율 ≥ 100)·근접(≥ near_pct)·정상·자료 없음으로 센다. latest 기간은 가장 최근 정상 값, 나머지는 기간 중 최대 비율로 가른다.
    group_by: status 상태별 개수 + 정상이 아닌 굴뚝 · sigungu 시군구별 · site 사업장별 묶음(굴뚝을 나열하지 않고 묶어서 센다, 2026-12-05)
    · stack 사업장별 묶음 + 그 안의 굴뚝 전부를 상태와 함께(12-07 운영: '이천시 굴뚝들 리스트'가 3번 실패. 굴뚝마다 한 줄이면 경기도 417줄이라 사업장 줄 안에 적는다)."""
    _check_item(item)
    if group_by not in GROUP_BY:
        raise ValueError("묶는 기준은 상태·시군구·사업장·굴뚝 중 하나입니다.")
    where, sp = scope.sql()
    if period.id == "latest":
        pick = "(SELECT v.ratio_pct FROM obs.v_valid_measurement v WHERE v.stack_key = s.stack_key AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL ORDER BY v.measured_at DESC LIMIT 1)"
    else:
        pick = "(SELECT max(v.ratio_pct) FROM obs.v_valid_measurement v WHERE v.stack_key = s.stack_key AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s)"
    rows = db.query(
        f"""
        SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu, {pick} AS ratio
        FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id
        WHERE {where}
        """,
        [item, period.start, period.end, *sp],
    )

    if min_stacks and group_by in ("site", "stack"):  # 굴뚝 N개 이상 사업장만(12-07). 표를 자르기 전에 거른다(범위 안 굴뚝 수 기준)
        per_site: dict[str, int] = {}
        for r in rows:
            per_site[r["site_id"]] = per_site.get(r["site_id"], 0) + 1
        rows = [r for r in rows if per_site[r["site_id"]] >= min_stacks]

    def level(r: dict) -> str:
        if r["ratio"] is None:
            return "자료 없음"
        return "초과" if is_exceed(r["ratio"]) else ("근접" if r["ratio"] >= near_pct else "정상")

    counts = {"초과": 0, "근접": 0, "정상": 0, "자료 없음": 0}
    for r in rows:
        counts[level(r)] += 1
    if group_by != "status":
        res = _signal_groups(rows, level, counts, scope, item, period, as_of, group_by, near_pct, by_count=bool(min_stacks))
        if min_stacks:
            res.summary["min_stacks"] = min_stacks
            res.title = res.title.replace(" 사업장별", f" 굴뚝 {min_stacks}개 이상 사업장별", 1)
            res.notices = [n for n in res.notices if n != "이 범위에 굴뚝이 없습니다."]  # 굴뚝은 있는데 조건에 맞는 사업장이 없다(문장은 render)
        return res
    order = {"초과": 0, "근접": 1, "자료 없음": 2, "정상": 3}
    listed = sorted((r for r in rows if level(r) != "정상"), key=lambda r: (order[level(r)], -(r["ratio"] or 0), r["stack_key"]))
    limited = len(listed) > MAX_ROWS
    out = [
        {"subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "stack_key": r["stack_key"], "site_id": r["site_id"], "level": level(r), "ratio_pct": _round(r["ratio"], 1),
         "region": " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x)}
        for r in listed[:MAX_ROWS]
    ]
    res = ToolResult(
        tool, "ok" if rows else "empty", f"{scope.label} {ITEM_LABEL[item]} 상태 개수",
        [col("subject", "굴뚝"), col("level", "상태"), col("ratio_pct", "기준 대비", "%"), col("region", "지역")], out,
        {"n_stacks": len(rows), "counts": counts, "near_pct": near_pct, "n_listed": len(out), "limited": limited, "basis": "latest" if period.id == "latest" else "max"}, _meta(item, period, as_of),
    )
    if not rows:
        res.notices.append("이 범위에 굴뚝이 없습니다.")
    if limited:
        res.notices.append(f"정상이 아닌 굴뚝이 많아 초과·근접이 앞서도록 {MAX_ROWS}곳만 보여 드립니다.")
    return res


def _code_key(code: Any) -> tuple:
    """굴뚝 번호 정렬('2' < '10', '15-2'는 15 다음)."""
    return tuple(int(p) if p.isdigit() else 0 for p in str(code).split("-"))


def _signal_groups(rows: list[dict], level: Any, counts: dict, scope: Scope, item: str, period: Period, as_of: datetime | None, group_by: str, near_pct: float,
                   by_count: bool = False) -> ToolResult:
    """신호등을 시군구별·사업장별로 묶는다. 묶음 행은 초과 → 근접 → 자료 없음 → 굴뚝 수 순, 최대 MAX_ROWS."""
    groups: dict[tuple, dict] = {}
    for r in rows:
        if group_by in ("site", "stack"):
            key = (r["site_id"],)
            name = r["display_name"]
        elif group_by == "sido":
            key = (r["region_sido"] or "",)
            name = key[0] or "지역 정보 없음"
        else:
            key = (r["region_sido"] or "", r["region_sigungu"] or "")
            name = " ".join(x for x in key if x) or "지역 정보 없음"
        g = groups.setdefault(key, {"group": name, "region": " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x), "n_sites": set(),
                                    "n_stacks": 0, "초과": 0, "근접": 0, "정상": 0, "자료 없음": 0, "site_id": r["site_id"] if group_by in ("site", "stack") else None, "ratios": [], "stacks": []})
        g["n_stacks"] += 1
        g["stacks"].append((r["stack_code"], level(r), r["ratio"]))
        if r["ratio"] is not None:
            g["ratios"].append(float(r["ratio"]))
        g["n_sites"].add(r["site_id"])
        g[level(r)] += 1
    if by_count:  # 굴뚝 수 조건을 물었다: 굴뚝 많은 순(12-07)
        ordered = sorted(groups.values(), key=lambda g: (-g["n_stacks"], -g["초과"], g["group"]))
    else:
        ordered = sorted(groups.values(), key=lambda g: (-g["초과"], -g["근접"], -g["자료 없음"], -g["n_stacks"], g["group"]))
    out = []
    for g in ordered[:MAX_ROWS]:
        rs = g["ratios"]
        row = {"group": g["group"], "n_stacks": g["n_stacks"], "exceed": g["초과"], "near": g["근접"], "normal": g["정상"], "no_data": g["자료 없음"],
               "mean_ratio": _round(sum(rs) / len(rs), 1) if rs else None, "max_ratio": _round(max(rs), 1) if rs else None}
        if group_by in ("site", "stack"):
            row.update(site_id=g["site_id"], region=g["region"])
        if group_by == "stack":
            row["stacks"] = " · ".join(f"{code}({lv}{'' if ratio is None else f' {_round(ratio, 1)}%'})" for code, lv, ratio in sorted(g["stacks"], key=lambda x: _code_key(x[0])))
        else:
            row["n_sites"] = len(g["n_sites"])
        out.append(row)
    word = {"site": "사업장", "stack": "사업장", "sido": "시도"}.get(group_by, "시군구")
    cols = [col("group", word)] + ([col("region", "지역")] if group_by in ("site", "stack") else [col("n_sites", "사업장 수")]) + ([col("stacks", "굴뚝(상태 기준 대비)")] if group_by == "stack" else []) + [
        col("n_stacks", "굴뚝 수"), col("exceed", "초과"), col("near", "근접"), col("normal", "정상"), col("no_data", "자료 없음"),
        col("mean_ratio", "기준 대비 평균", "%"), col("max_ratio", "기준 대비 최고", "%")]
    res = ToolResult(
        "signal_groups", "ok" if rows else "empty", f"{scope.label} {ITEM_LABEL[item]} " + ("사업장별 굴뚝 목록" if group_by == "stack" else f"{word}별 상태"), cols, out,
        {"n_stacks": len(rows), "n_sites": len({r['site_id'] for r in rows}), "n_groups": len(groups), "group_by": group_by, "counts": counts, "near_pct": near_pct,
         "basis": "latest" if period.id == "latest" else "max", "limited": len(groups) > MAX_ROWS}, _meta(item, period, as_of),
    )
    if not rows:
        res.notices.append("이 범위에 굴뚝이 없습니다.")
    if len(groups) > MAX_ROWS:
        res.notices.append(f"{word}이 많아 초과·근접이 많은 순으로 {MAX_ROWS}곳만 보여 드립니다.")
    return res


# ── 초과 이력·지속 시간 ───────────────────────────────────────
def _exceed_runs(rows: list[dict]) -> list[dict]:
    """초과(비율 ≥ 100) 칸을 이어진 묶음으로 만든다. 칸은 measured_at 오름차순, 30분 간격이면 이어진 것이다."""
    runs: list[dict] = []
    for r in rows:
        t = r["measured_at"]
        if runs and t - runs[-1]["last"] <= SLOT:
            run = runs[-1]
            run["last"], run["slots"] = t, run["slots"] + 1
            run["max_ratio"] = max(run["max_ratio"], r["ratio_pct"])
        else:
            runs.append({"start": t, "last": t, "slots": 1, "max_ratio": r["ratio_pct"]})
    return runs


def exceed_history(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """범위의 굴뚝별 초과 이력: 넘은 칸 수·넘은 날 수·이어진 묶음 수(=횟수). 기준은 허용기준 100%."""
    _check_item(item)
    where, sp = scope.sql()
    rows = db.query(
        f"""
        SELECT s.stack_key, s.stack_code, si.display_name, v.measured_at, v.ratio_pct
        {FROM_VALID}
        WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where} AND v.ratio_pct {EXCEED_SQL}
        ORDER BY s.stack_key, v.measured_at
        """,
        [item, period.start, period.end, *sp],
    )
    n_rep = db.query(f"SELECT count(DISTINCT s.stack_key) AS n {FROM_VALID} WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where}", [item, period.start, period.end, *sp])[0]["n"]
    by_stack: dict[str, list[dict]] = {}
    for r in rows:
        by_stack.setdefault(r["stack_key"], []).append(r)
    items = []
    for key, rs in by_stack.items():
        runs = _exceed_runs(rs)
        items.append({
            "subject": f"{rs[0]['display_name']} 굴뚝 {rs[0]['stack_code']}", "stack_key": key, "n_events": len(runs), "n_slots": len(rs),
            "n_days": len({x["measured_at"].date() for x in rs}), "max_ratio_pct": _round(max(x["ratio_pct"] for x in rs), 1), "last_at": rs[-1]["measured_at"],
        })
    items.sort(key=lambda x: (-x["n_events"], -x["n_slots"], x["stack_key"]))
    limited = len(items) > MAX_ROWS
    res = ToolResult(
        "exceed_history", "ok" if int(n_rep) else "empty", f"{scope.label} {ITEM_LABEL[item]} 허용기준 초과 이력",
        [col("subject", "굴뚝"), col("n_events", "초과 횟수"), col("n_slots", "넘은 칸 수"), col("n_days", "넘은 날 수"), col("max_ratio_pct", "기준 대비 최대", "%"), col("last_at", "마지막")], items[:MAX_ROWS],
        {"n_reporting": int(n_rep), "n_exceeding": len(items), "total_events": sum(x["n_events"] for x in items), "limited": limited}, _meta(item, period, as_of),
    )
    if not int(n_rep):
        res.notices.append("이 범위·기간에는 정상 숫자 관측이 있는 굴뚝이 없습니다.")
    if limited:
        res.notices.append(f"초과한 굴뚝이 많아 횟수가 많은 {MAX_ROWS}곳만 보여 드립니다.")
    return res


def exceed_duration(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """굴뚝 하나의 초과 묶음(이어진 칸)별 시작·끝·지속 시간. 지속 시간은 넘은 칸 수 × 30분이다."""
    _check_item(item)
    if scope.kind != "stack":
        raise ValueError("굴뚝 하나를 정해야 합니다.")
    rows = db.query(
        f"SELECT measured_at, ratio_pct FROM obs.v_valid_measurement WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s AND ratio_pct {EXCEED_SQL} ORDER BY measured_at",
        [scope.stack_key, item, period.start, period.end],
    )
    runs = _exceed_runs(rows)
    out = [{"from": r["start"], "to": r["last"] + SLOT, "slots": r["slots"], "minutes": r["slots"] * 30, "max_ratio_pct": _round(r["max_ratio"], 1)} for r in runs]
    longest = max((r["slots"] * 30 for r in runs), default=0)
    res = ToolResult(
        "exceed_duration", "ok", f"{stack_label(db, scope.stack_key or '')} {ITEM_LABEL[item]} 초과 지속 시간",
        [col("from", "시작"), col("to", "끝"), col("minutes", "지속", "분"), col("max_ratio_pct", "기준 대비 최대", "%")], out,
        {"n_events": len(out), "total_minutes": sum(x["minutes"] for x in out), "longest_minutes": longest}, _meta(item, period, as_of),
    )
    if not out:
        res.notices.append("이 기간에는 허용기준을 넘은 칸이 없습니다.")
    return res


# ── 제외·상태 코드 ────────────────────────────────────────────
STATUS_IDS = {"stopped": 1, "checking": 2, "no_signal": 3, "maintenance": 4, "inspection": 5, "not_monitored": 8, "ambiguous": 9, "other": 99, "null_value": 0}
STATUS_KO = {"stopped": "가동중지", "checking": "확인중", "no_signal": "미수신", "maintenance": "보수중", "inspection": "점검중", "not_monitored": "미측정",
             "ambiguous": "확인 불가", "other": "기타", "null_value": "값 없음"}
EXCLUDED_GROUP = ("reason", "stack", "site", "sigungu")


def excluded(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None, status: str | None = None, group_by: str | None = None) -> ToolResult:
    """정상 값이 아닌 칸(상태 코드가 붙은 칸 + 상태는 정상인데 값이 null인 칸)을 센다. 행이 아예 없는 칸(수신 기록 없음)은 여기 없다(reception·gaps).
    - 굴뚝·사업장: 굴뚝 × 이유(기본). 전국·지역·여러 사업장: 굴뚝별 칸 수가 많은 순(기본 group_by=stack).
    - status: 한 상태만(가동중지 stopped·점검 inspection·보수 maintenance·확인중 checking·미수신 no_signal·값 null null_value 등).
    - group_by: reason 이유별 · stack 굴뚝별 · site 사업장별 · sigungu 시군구별(2026-12-05: '가동중지 가장 많은 곳'·'지역별 점검 칸')."""
    _check_item(item)
    if status is not None and status not in STATUS_IDS:
        raise ValueError("상태는 가동중지·확인중·미수신·보수중·점검중·미측정·확인 불가·기타·값 없음 중 하나입니다.")
    narrow = scope.kind in ("stack", "site")
    gb = group_by or ("detail" if narrow else "stack")
    if gb not in (*EXCLUDED_GROUP, "detail"):
        raise ValueError("묶는 기준은 이유·굴뚝·사업장·시군구 중 하나입니다.")
    where, sp = scope.sql()
    reason = "CASE WHEN m.status_code = 0 THEN '값 없음(상태 정상)' ELSE c.display_ko END"
    cond = "(m.status_code <> 0 OR m.value IS NULL)"
    params: list = [item, period.start, period.end, *sp]
    if status is not None:
        cond = "m.status_code = 0 AND m.value IS NULL" if status == "null_value" else "m.status_code = %s"
        if status != "null_value":
            params.append(STATUS_IDS[status])
    keys = {"detail": "s.stack_key, s.stack_code, si.display_name, si.region_sido, si.region_sigungu, " + reason,
            "reason": reason, "stack": "s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu",
            "site": "si.site_id, si.display_name, si.region_sido, si.region_sigungu", "sigungu": "si.region_sido, si.region_sigungu"}[gb]
    rows = db.query(
        f"""
        SELECT {keys}{' AS reason' if gb in ('detail', 'reason') else ''}, count(*) AS n, count(DISTINCT s.stack_key) AS n_stacks,
               min(m.measured_at) AS first_at, max(m.measured_at) AS last_at
        FROM obs.measurement_30m m
        JOIN ref.v_stack s ON s.stack_key = m.stack_key JOIN ref.site si ON si.site_id = s.site_id JOIN ref.status_code c ON c.code = m.status_code
        WHERE m.item = %s AND m.measured_at >= %s AND m.measured_at < %s AND {where} AND {cond}
        GROUP BY {keys}
        ORDER BY {'s.stack_code, n DESC' if gb == 'detail' else 'n DESC'}
        LIMIT {MAX_ROWS * 10 if gb == 'detail' else MAX_ROWS + 1}
        """,
        params,
    )
    by_reason = db.query(
        f"""SELECT {reason} AS reason, count(*) AS n FROM obs.measurement_30m m
        JOIN ref.v_stack s ON s.stack_key = m.stack_key JOIN ref.site si ON si.site_id = s.site_id JOIN ref.status_code c ON c.code = m.status_code
        WHERE m.item = %s AND m.measured_at >= %s AND m.measured_at < %s AND {where} AND {cond} GROUP BY 1 ORDER BY 2 DESC""",
        params,
    ) if gb != "reason" else rows
    totals = {r["reason"]: int(r["n"]) for r in by_reason}

    def region(r: dict) -> str:
        return " ".join(x for x in (r.get("region_sido"), r.get("region_sigungu")) if x)

    if gb == "detail":
        out = [{"subject": f"굴뚝 {r['stack_code']}" if scope.kind == "site" else f"{r['display_name']} 굴뚝 {r['stack_code']}", "reason": r["reason"], "slots": int(r["n"]),
                "minutes": int(r["n"]) * 30, "first_at": r["first_at"], "last_at": r["last_at"]} for r in rows[:MAX_ROWS]]
        cols = [col("subject", "굴뚝"), col("reason", "이유"), col("slots", "칸 수"), col("minutes", "시간", "분"), col("first_at", "처음"), col("last_at", "마지막")]
    elif gb == "reason":
        out = [{"reason": r["reason"], "slots": int(r["n"]), "minutes": int(r["n"]) * 30, "n_stacks": int(r["n_stacks"])} for r in rows[:MAX_ROWS]]
        cols = [col("reason", "이유"), col("slots", "칸 수"), col("minutes", "시간", "분"), col("n_stacks", "굴뚝 수")]
    else:
        name = {"stack": lambda r: f"{r['display_name']} 굴뚝 {r['stack_code']}", "site": lambda r: r["display_name"], "sigungu": lambda r: region(r) or "지역 정보 없음"}[gb]
        out = []
        for i, r in enumerate(rows[:MAX_ROWS], start=1):
            row = {"rank": i, "group": name(r), "slots": int(r["n"]), "minutes": int(r["n"]) * 30, "n_stacks": int(r["n_stacks"])}
            if gb in ("stack", "site"):
                row["region"] = region(r)
                row["site_id"] = r["site_id"]
            if gb == "stack":
                row["stack_key"] = r["stack_key"]
            out.append(row)
        word = {"stack": "굴뚝", "site": "사업장", "sigungu": "시군구"}[gb]
        cols = [col("rank", "순위"), col("group", word), col("slots", "칸 수"), col("minutes", "시간", "분")] + ([] if gb == "stack" else [col("n_stacks", "굴뚝 수")]) + (
            [col("region", "지역")] if gb in ("stack", "site") else [])
    label = STATUS_KO.get(status or "", "")
    title = f"{scope.label} {ITEM_LABEL[item]} " + (f"'{label}' 칸" if label else "계산에서 빠진 칸") + ({"stack": " 많은 굴뚝", "site": " 사업장별", "sigungu": " 시군구별", "reason": " 이유별"}.get(gb, ""))
    limited = len(rows) > MAX_ROWS
    res = ToolResult(
        "excluded", "ok", title, cols, out,
        {"n_slots": sum(totals.values()), "by_reason": totals, "limited": limited, "group_by": gb, "status": status}, _meta(item, period, as_of),
    )
    if not rows:
        res.notices.append("이 기간에는 " + (f"'{label}' 칸이 없습니다." if label else "상태 코드로 빠진 칸이 없습니다."))
    if limited:
        res.notices.append(f"항목이 많아 칸 수가 많은 순으로 {MAX_ROWS}줄만 보여 드립니다.")
    if not narrow:
        res.notices.append("값이 아예 들어오지 않은 칸(수신 기록 없음)은 여기에 없습니다. 수신 현황에서 보실 수 있습니다.")
    return res


# ── 결측·빈 구간 ──────────────────────────────────────────────
def gap_runs(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """칸마다 값이 있었는지 보고, 값이 없는 구간을 이유와 함께 묶는다(행이 없는 칸은 '수신 기록 없음')."""
    _check_item(item)
    if scope.kind != "stack":
        raise ValueError("굴뚝 하나를 정해야 합니다.")
    rows = db.query(
        """
        SELECT m.measured_at, m.status_code, c.display_ko FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
        WHERE m.stack_key = %s AND m.item = %s AND m.measured_at >= %s AND m.measured_at < %s
        """,
        [scope.stack_key, item, period.start, period.end],
    )
    by_time = {r["measured_at"]: (r["status_code"], r["display_ko"]) for r in rows}
    runs: list[dict] = []
    t = period.start
    while t < period.end:
        code, why = by_time.get(t, (None, "수신 기록 없음"))
        if code != 0:  # 정상 값이 아닌 칸
            if runs and runs[-1]["reason"] == why and runs[-1]["end"] == t:
                runs[-1]["end"], runs[-1]["slots"] = t + SLOT, runs[-1]["slots"] + 1
            else:
                runs.append({"start": t, "end": t + SLOT, "slots": 1, "reason": why})
        t += SLOT
    out = [{"from": r["start"], "to": r["end"], "slots": r["slots"], "minutes": r["slots"] * 30, "reason": r["reason"]} for r in runs]
    totals: dict[str, int] = {}
    for r in runs:
        totals[r["reason"]] = totals.get(r["reason"], 0) + r["slots"]
    res = ToolResult(
        "gap_runs", "ok", f"{stack_label(db, scope.stack_key or '')} {ITEM_LABEL[item]} 비어 있는 구간",
        [col("from", "시작"), col("to", "끝"), col("minutes", "길이", "분"), col("reason", "이유")], out,
        {"n_runs": len(out), "n_gap_slots": sum(r["slots"] for r in runs), "n_slots": period.slots, "by_reason": totals}, _meta(item, period, as_of),
    )
    if not out:
        res.notices.append("이 기간에는 비어 있는 구간이 없습니다.")
    return res


# ── 수신 현황 ─────────────────────────────────────────────────
def reception(db: Db, scope: Scope, item: str, period: Period, view: str, as_of: datetime | None) -> ToolResult:
    """view: missing 정상 값이 한 번도 없었던 굴뚝 · rate 굴뚝별 수신률(정상 칸/기대 칸)"""
    _check_item(item)
    if view not in ("missing", "rate"):
        raise ValueError("지원하지 않는 보기입니다.")
    where, sp = scope.sql()
    rows = db.query(
        f"""
        SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido,
               count(m.*) AS n_rows, count(m.*) FILTER (WHERE m.status_code = 0) AS n_ok, max(m.measured_at) FILTER (WHERE m.status_code = 0) AS last_ok
        FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id
        LEFT JOIN obs.measurement_30m m ON m.stack_key = s.stack_key AND m.item = %s AND m.measured_at >= %s AND m.measured_at < %s
        WHERE {where}
        GROUP BY s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido
        """,
        [item, period.start, period.end, *sp],
    )
    expected = max(period.slots, 1)
    items = [
        {"subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "stack_key": r["stack_key"], "sido": r["region_sido"], "n_ok": int(r["n_ok"]), "n_rows": int(r["n_rows"]),
         "rate_pct": round(100 * int(r["n_ok"]) / expected, 1), "last_ok": r["last_ok"]}
        for r in rows
    ]
    total = len(items)
    if view == "missing":
        # 받은 칸이 적은 순(아예 안 들어온 곳 = 통신 두절 의심이 먼저) → 이름순. 첫 행이 가장 심각한 곳이 되고 꼬리물기도 그 굴뚝을 권한다(2026-12-03)
        out = sorted((x for x in items if x["n_ok"] == 0), key=lambda x: (x["n_rows"], x["subject"]))[:MAX_ROWS]
        cols = [col("subject", "굴뚝"), col("n_rows", "받은 칸"), col("last_ok", "마지막 정상 수신")]
        title = f"{scope.label} {ITEM_LABEL[item]} 정상 값이 없던 굴뚝"
    else:
        out = sorted(items, key=lambda x: (x["rate_pct"], x["subject"]))[:MAX_ROWS]
        cols = [col("subject", "굴뚝"), col("rate_pct", "정상 수신률", "%"), col("n_ok", "정상 칸"), col("n_rows", "받은 칸")]
        title = f"{scope.label} {ITEM_LABEL[item]} 수신률이 낮은 굴뚝"
    rate_all = round(100 * sum(x["n_ok"] for x in items) / (expected * total), 1) if total else None
    res = ToolResult("reception", "ok" if total else "empty", title, cols, out, {"n_stacks": total, "n_listed": len(out), "rate_all_pct": rate_all, "expected_slots": period.slots}, _meta(item, period, as_of))
    if not total:
        res.notices.append("이 범위에 굴뚝이 없습니다.")
    return res


# ── 추이 ──────────────────────────────────────────────────────
GRAINS = {"slot": None, "hour": "hour", "day": "day"}


SITE_TREND_MAX = 10  # 사업장 추이에 넣는 굴뚝 수(기간 중 최고 비율 높은 순)


def site_trend(db: Db, scope: Scope, item: str, period: Period, grain: str, as_of: datetime | None) -> ToolResult:
    """사업장 하나의 굴뚝별 추이(12-08 C-1, 튜토리얼 예시 '○○ 사업장 오늘 추세'): 시각 × 굴뚝 표, 칸은 그 단위 안 기준 대비 % 최대."""
    unit = GRAINS[grain]
    stacks = db.query("SELECT s.stack_key, s.stack_code FROM ref.v_stack s WHERE s.site_id = %s ORDER BY s.stack_code", [scope.site_ids[0]])
    keys = [x["stack_key"] for x in stacks]
    bucket = "v.measured_at" if unit is None else f"date_trunc('{unit}', v.measured_at)"  # 허용 목록 값만 SQL에 들어간다
    pts = db.query(
        f"""SELECT v.stack_key, {bucket} AS t, max(v.ratio_pct) AS ratio FROM obs.v_valid_measurement v
            WHERE v.stack_key = ANY(%s) AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s GROUP BY 1, 2 ORDER BY 2""",
        [keys, item, period.start, period.end],
    ) if keys else []
    peak: dict[str, float] = {}
    for r in pts:
        if r["ratio"] is not None:
            peak[r["stack_key"]] = max(peak.get(r["stack_key"], 0.0), float(r["ratio"]))
    code = {x["stack_key"]: x["stack_code"] for x in stacks}
    shown = sorted(peak, key=lambda k: -peak[k])[:SITE_TREND_MAX]
    by_t: dict[datetime, dict] = {}
    for r in pts:
        if r["stack_key"] in shown:
            by_t.setdefault(r["t"], {"t": r["t"]})[f"s_{code[r['stack_key']]}"] = _round(r["ratio"], 1)
    rows = [by_t[t] for t in sorted(by_t)]
    ordered = sorted(shown, key=lambda k: str(code[k]))
    names = {"slot": "30분", "hour": "1시간", "day": "하루"}
    cols = [col("t", "시각"), *[col(f"s_{code[k]}", f"굴뚝 {code[k]} 기준 대비" + ("" if grain == "slot" else "(그 안 최대)"), "%") for k in ordered]]
    top = max(shown, key=lambda k: peak[k]) if shown else None
    summary = {"grain": grain, "n_points": len(rows), "n_stacks": len(stacks), "n_listed": len(shown),
               "max_ratio_pct": _round(peak[top], 1) if top else None, "top_stack": f"굴뚝 {code[top]}" if top else None}
    res = ToolResult("trend", "ok" if rows else "empty", f"{scope.label} {ITEM_LABEL[item]} 굴뚝별 {names[grain]} 추이", cols, rows, summary, _meta(item, period, as_of))
    if not rows:
        res.notices.append("이 기간에는 그릴 관측이 없습니다.")
    elif len(peak) > SITE_TREND_MAX:
        res.notices.append(f"굴뚝 {len(peak)}개 중 기간 중 비율이 높은 {SITE_TREND_MAX}개만 넣었습니다.")
    return res


def trend(db: Db, scope: Scope, item: str, period: Period, grain: str, as_of: datetime | None) -> ToolResult:
    _check_item(item)
    if scope.kind == "site" and scope.site_ids and grain in GRAINS:  # 사업장: 굴뚝별 추이(12-08 C-1)
        return site_trend(db, scope, item, period, grain, as_of)
    if scope.kind != "stack" or grain not in GRAINS:
        raise ValueError("굴뚝 하나(또는 사업장 하나)와 단위를 정해야 합니다.")
    p = [scope.stack_key, item, period.start, period.end]
    if GRAINS[grain] is None:
        pts = db.query(
            """
            SELECT m.measured_at AS t, m.value, m.ratio_pct, m.status_code, c.display_ko AS status
            FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
            WHERE m.stack_key = %s AND m.item = %s AND m.measured_at >= %s AND m.measured_at < %s ORDER BY m.measured_at
            """,
            p,
        )
        rows = [{"t": r["t"], "value": _round(r["value"]), "ratio_pct": _round(r["ratio_pct"], 1), "status": "" if r["status_code"] == 0 else r["status"]} for r in pts]
    else:
        unit = GRAINS[grain]  # 'hour' | 'day' (허용 목록 값만 SQL에 들어간다)
        pts = db.query(
            f"""
            SELECT date_trunc('{unit}', v.measured_at) AS t, avg(v.value) AS value, max(v.value) AS max_value,
                   max(v.ratio_pct) AS max_ratio, count(*) AS n_used
            FROM obs.v_valid_measurement v WHERE v.stack_key = %s AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s
            GROUP BY 1 ORDER BY 1
            """,
            p,
        )
        rows = [{"t": r["t"], "value": _round(r["value"]), "max_value": _round(r["max_value"]), "ratio_pct": _round(r["max_ratio"], 1), "n_used": int(r["n_used"]), "status": ""} for r in pts]
    names = {"slot": "30분", "hour": "1시간 평균", "day": "하루 평균"}
    res = ToolResult(
        "trend", "ok" if rows else "empty", f"{stack_label(db, scope.stack_key or '')} {ITEM_LABEL[item]} {names[grain]} 추이",
        # 1시간·하루 단위: 값은 평균, 기준 대비는 그 단위 안 30분 값의 최대다(평균 40 ppm 옆에 120%가 보여 어긋나 보이던 표시. 12-03 브릿지 요약 시험에서 발견)
        [col("t", "시각"), col("value", "값" if grain == "slot" else "평균값", unit_of(item)), col("ratio_pct", "기준 대비" if grain == "slot" else "기준 대비(그 안 최대)", "%"), col("status", "상태")],
        rows, {"grain": grain, "n_points": len(rows), "max_ratio_pct": max((r["ratio_pct"] for r in rows if r.get("ratio_pct") is not None), default=None)},  # max_ratio_pct: 꼬리물기가 '넘은 적 있나'를 본다
        _meta(item, period, as_of),
    )
    if not rows:
        res.notices.append("이 기간에는 그릴 관측이 없습니다.")
    return res


# ── 마지막 정상 수신·기준 여유·상태 코드 설명 ─────────────────
def last_ok(db: Db, scope: Scope, item: str, as_of: datetime | None) -> ToolResult:
    _check_item(item)
    if scope.kind != "stack":
        raise ValueError("굴뚝 하나를 정해야 합니다.")
    rows = db.query(
        "SELECT measured_at, value, ratio_pct FROM obs.v_valid_measurement WHERE stack_key = %s AND item = %s AND value IS NOT NULL ORDER BY measured_at DESC LIMIT 1",
        [scope.stack_key, item],
    )
    title = stack_label(db, scope.stack_key or "")
    if not rows:
        return ToolResult("last_ok", "empty", title, meta=_meta(item, None, as_of), notices=["정상 값을 받은 기록이 없습니다."])
    r = rows[0]
    lag = (as_of - r["measured_at"]) if as_of else None
    return ToolResult(
        "last_ok", "ok", title,
        summary={"at": r["measured_at"], "value": _round(r["value"]), "ratio_pct": _round(r["ratio_pct"], 1), "minutes_ago": int(lag / timedelta(minutes=1)) if lag is not None else None},
        meta=_meta(item, None, as_of),
    )


def first_seen(db: Db, scope: Scope, item: str, as_of: datetime | None) -> ToolResult:
    """자료가 언제부터 있나(2026-12-05): 처음 들어온 행(상태 포함)과 처음 정상 값. 적재된 자료 안에서만 본다."""
    _check_item(item)
    if scope.kind != "stack":
        raise ValueError("굴뚝 하나를 정해야 합니다.")
    row = db.query(
        """SELECT min(measured_at) AS first_row, min(measured_at) FILTER (WHERE status_code = 0 AND value IS NOT NULL) AS first_ok,
                  count(*) AS n_rows FROM obs.measurement_30m WHERE stack_key = %s AND item = %s""",
        [scope.stack_key, item],
    )[0]
    title = stack_label(db, scope.stack_key or "")
    if not row["first_row"]:
        return ToolResult("first_seen", "empty", title, meta=_meta(item, None, as_of), notices=["이 굴뚝의 자료가 아직 없습니다."])
    since = db.query("SELECT min(measured_at) AS t FROM obs.measurement_30m")[0]["t"]
    res = ToolResult("first_seen", "ok", title, summary={"first_row": row["first_row"], "first_ok": row["first_ok"], "n_rows": int(row["n_rows"]), "store_since": since},
                     meta=_meta(item, None, as_of))
    if since and row["first_row"] <= since:
        res.notices.append(f"서비스 자료는 {since:%Y-%m-%d}부터 쌓여 있어 그보다 앞선 자료는 여기서 볼 수 없습니다.")
    return res


def hour_pattern(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """시간대별 패턴(2026-12-05): 기간 안 정상 값을 시각(0~23시)별로 평균. 여러 굴뚝이면 굴뚝들을 합쳐 평균한다."""
    _check_item(item)
    where, sp = scope.sql()
    rows = db.query(
        f"""
        SELECT extract(hour FROM v.measured_at)::int AS hour, avg(v.value) AS mean, avg(v.ratio_pct) AS mean_ratio, max(v.value) AS max,
               count(*) AS n, count(DISTINCT v.stack_key) AS n_stacks
        {FROM_VALID}
        WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND {where} AND v.value IS NOT NULL
        GROUP BY 1 ORDER BY 1
        """,
        [item, period.start, period.end, *sp],
    )
    title = (stack_label(db, scope.stack_key or "") if scope.kind == "stack" else scope.label) + f" {ITEM_LABEL[item]} 시간대별 평균"
    out = [{"hour": f"{int(r['hour']):02d}시", "mean": _round(r["mean"]), "mean_ratio": _round(r["mean_ratio"], 1), "max": _round(r["max"]), "n": int(r["n"])} for r in rows]
    if not out:
        return ToolResult("hour_pattern", "empty", title, meta=_meta(item, period, as_of), notices=["이 기간에는 정상 값이 없어 시간대별로 볼 수 없습니다."])
    hi = max(out, key=lambda x: x["mean"] or 0)
    lo = min(out, key=lambda x: x["mean"] if x["mean"] is not None else 1e18)
    return ToolResult(
        "hour_pattern", "ok", title,
        [col("hour", "시각"), col("mean", "평균", unit_of(item)), col("mean_ratio", "기준 대비 평균", "%"), col("max", "최고", unit_of(item)), col("n", "값 수")], out,
        {"peak_hour": hi["hour"], "peak_mean": hi["mean"], "low_hour": lo["hour"], "low_mean": lo["mean"], "n_values": sum(x["n"] for x in out),
         "n_stacks": max(int(r["n_stacks"]) for r in rows), "n_hours": len(out)},
        _meta(item, period, as_of),
    )


# 상태 코드의 뜻. DB 설명 칸(ref.status_code.explanation_ko)이 차면 그 글을 쓴다.
# 근거: C의 상태 규칙(원문 문구·미측정·확인 불가), 업무편람의 자료 처리 기준(보수중·기기점검·가동중지). 자료에 없는 원인은 적지 않는다
STATUS_MEANING = {
    0: "측정값이 정상으로 들어온 칸입니다.",
    1: "배출시설이 가동을 멈춘 동안의 칸입니다.",
    2: "측정자료를 확인하는 중이라 값이 아직 나오지 않은 칸입니다. 나중에 가동중지 등 다른 상태로 바뀌기도 합니다.",
    3: "측정 자료가 들어오지 않은 칸입니다. 왜 들어오지 않았는지는 공개 자료에 없습니다.",
    4: "측정기기를 고치거나 점검하는 기간으로 표시된 칸입니다.",
    5: "공개 자료에 '기기점검'으로 나온 칸입니다. 교정 중이거나 동작 불량처럼 측정기기 상태가 정상이 아닐 때 표시됩니다.",
    8: "그 굴뚝에서 측정하지 않는 물질입니다.",
    9: "지역·사업장·번호가 같은 굴뚝 자료가 둘 이상인데 값이 서로 달라 어느 값인지 정할 수 없는 칸입니다.",
    99: "위에 들지 않는 다른 표시가 붙은 칸입니다.",
}


def status_help(db: Db) -> ToolResult:
    rows = db.query("SELECT code, display_ko, explanation_ko, counts_in_stats FROM ref.status_code ORDER BY code")
    out = [{"code": r["code"], "name": r["display_ko"], "meaning": r["explanation_ko"] or STATUS_MEANING.get(r["code"], "설명이 없는 상태입니다."), "counted": "계산에 씀" if r["counts_in_stats"] else "계산에서 뺌"} for r in rows]
    return ToolResult("status_help", "ok", "상태 코드의 뜻", [col("name", "상태"), col("meaning", "뜻"), col("counted", "통계")], out, {"n_codes": len(out)}, Meta())
