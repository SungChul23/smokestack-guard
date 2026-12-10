"""리포트 카드 조회 3개(spec 322): 운영 요약 리포트(period_report) · 이번 달 성적표(month_card) · 민원 대응 한 장(complaint_sheet).

규칙(spec 322 FR-1~FR-5):
- 모든 숫자와 문장은 코드가 만든다. 모델은 도구와 칸(대상·기간)만 고르고 본문을 쓰지 않는다.
- 값이 없는 칸은 0이 아니라 None("-")이다. 집계는 정상 수신 칸(상태 0, 값 있음)만 쓰고, 쓴 칸 수를 개요에 적는다.
- 초과는 허용기준 100% 이상인 30분 칸이다(기존 attention(exceed)와 같은 정의). 90%는 '근접'으로만 따로 본다.
- 판정·상태 문구(정상·주의·경고)는 만들지 않는다. 경고 원인도 분석하지 않는다(E 연결 전).
- 한 번에 보여 주는 굴뚝은 40곳까지다. 넘으면 초과가 많은 순으로 자르고 알린다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import (
    ALL_ITEMS,
    EXCEED_SQL,
    ITEM_LABEL,
    ITEMS,
    NOT_EXCEED_SQL,
    SLOT,
    Db,
    Meta,
    Period,
    Scope,
    ToolResult,
    _slots,
    col,
    stacks_on,
    stacks_sql,
    unit_of,
)
from app.tools.queries import MAX_ROWS, exceed_history
from app.tools.report_pdfdata import (
    chart_points,
    csv_columns,
    csv_guide,
    csv_rows,
    granularity,
    is_one_day,
    kpi_totals,
    range_label,
)

LAG_NOTE = "공개 API 자료는 최소 약 70분 늦게 들어와, 가장 최근 구간은 칸이 적을 수 있습니다."
BASIS_NOTE = "초과는 허용기준 100% 이상인 30분 칸입니다(90% 이상 100% 미만은 '근접'으로만 봅니다). 허용기준은 자료에 실린 값입니다."
DISCLAIMER = "참고용이며 법적 효력이 없습니다."
IN_PROGRESS = ("today", "month")  # 아직 끝나지 않은 기간(진행 중 표시)
SERIES_STACKS = 10  # PDF 그래프용 시계열: 정렬 순서(초과 많은 순) 상위 10곳
SERIES_MAX_SLOTS = 144  # 3일(144칸)을 넘는 기간은 시계열을 넣지 않는다(series_omitted)


# ── 기간 ──────────────────────────────────────────────────────
def prior_period(p: Period) -> Period:
    """비교할 직전 기간. 이번 달은 지난달의 같은 일수, 지난달은 그 앞달 전체, 나머지는 바로 앞의 같은 길이."""
    if p.id == "month":
        last_start = (p.start - timedelta(days=1)).replace(day=1)
        end = min(last_start + (p.end - p.start), p.start)
        return Period("prior", f"{last_start.year}-{last_start.month:02d} 지난달 같은 일수", last_start, end, _slots(last_start, end))
    if p.id == "last_month":
        start = (p.start - timedelta(days=1)).replace(day=1)
        return Period("prior", f"{start.year}-{start.month:02d} 그 앞달", start, p.start, _slots(start, p.start))
    length = p.end - p.start
    start = p.start - length
    if start.time() == datetime.min.time() and length % timedelta(days=1) == timedelta(0):
        days = length // timedelta(days=1)
        label = f"{start:%m-%d} 하루" if days == 1 else f"{start:%m-%d} ~ {(p.start - timedelta(days=1)):%m-%d}"
    else:
        label = f"{start:%m-%d %H:%M} ~ {p.start:%m-%d %H:%M}"
    return Period("prior", label, start, p.start, _slots(start, p.start))


# ── 굴뚝별 집계(물질마다) ─────────────────────────────────────
def _aggregate(db: Db, scope: Scope, period: Period, items: tuple[str, ...]) -> dict[str, dict]:
    """굴뚝별·물질별 집계. 행이 하나도 없는 굴뚝도 목록에 남긴다(수신 현황에 필요하다)."""
    where, sp = scope.sql()
    rows = db.query(
        f"""
        WITH st AS ({stacks_sql(where)}), a AS (
        SELECT st.stack_key, st.stack_code, st.site_id, st.display_name, m.item,
               count(m.*) AS n_rows,
               count(m.*) FILTER (WHERE m.status_code = 0 AND m.value IS NOT NULL) AS n_ok,
               max(m.value) FILTER (WHERE m.status_code = 0) AS max_v,
               avg(m.value) FILTER (WHERE m.status_code = 0) AS mean_v,
               max(m.limit_value) FILTER (WHERE m.status_code = 0) AS limit_v,
               count(m.*) FILTER (WHERE m.status_code = 0 AND m.ratio_pct {EXCEED_SQL}) AS n_exceed,
               count(m.*) FILTER (WHERE m.status_code = 0 AND m.ratio_pct >= 90 AND m.ratio_pct {NOT_EXCEED_SQL}) AS n_near,
               max(m.measured_at) FILTER (WHERE m.status_code = 0 AND m.value IS NOT NULL) AS last_ok
        FROM st LEFT JOIN obs.measurement_30m m ON {stacks_on(scope, "m")} AND m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s
        GROUP BY st.stack_key, st.stack_code, st.site_id, st.display_name, m.item)
        SELECT * FROM a ORDER BY stack_key COLLATE "default", item
        """,  # 굴뚝 순서는 언어 순서(묶은 뒤라 줄이 적다)
        [*sp, list(items), period.start, period.end],
    )
    max_at = {(r["stack_key"], r["item"]): r["measured_at"] for r in db.query(
        f"""
        WITH st AS ({stacks_sql(where)})
        SELECT DISTINCT ON (st.stack_key, m.item) st.stack_key, m.item, m.measured_at
        FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
        WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND m.status_code = 0 AND m.value IS NOT NULL
        ORDER BY st.stack_key, m.item, m.value DESC, m.measured_at
        """,
        [*sp, list(items), period.start, period.end],
    )}
    gaps = _gap_stats(db, scope, period, items)
    out: dict[str, dict] = {}
    expected = max(period.slots, 0)
    for r in rows:
        rec = out.setdefault(r["stack_key"], {"stack_key": r["stack_key"], "subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "site_id": r["site_id"],
                                              "site_name": r["display_name"], "stack_code": str(r["stack_code"]), "items": {}})
        if r["item"] is None:
            continue
        n_ok = int(r["n_ok"])
        rec["items"][r["item"]] = {
            "n_rows": int(r["n_rows"]), "n_ok": n_ok, "max": _r(r["max_v"]), "mean": _r(r["mean_v"]), "limit": _r(r["limit_v"]), "exceed": int(r["n_exceed"]), "near": int(r["n_near"]),
            "rate": round(100 * n_ok / expected, 1) if expected else None, "gap_min": max(expected - n_ok, 0) * 30, "last_ok": r["last_ok"],
            "max_at": max_at.get((r["stack_key"], r["item"])),
        }
        g = gaps.get((r["stack_key"], r["item"]))
        if g is None and n_ok == 0 and expected:  # 행은 있는데 정상 값이 하나도 없다: 기간 전체가 공백
            g = {"gap_max": expected, "gap_from": period.start, "gap_to": period.end, "gap_count": 1}
        rec["items"][r["item"]].update(g or {"gap_max": 0, "gap_from": None, "gap_to": None, "gap_count": 0})
    return out


def _gap_stats(db: Db, scope: Scope, period: Period, items: tuple[str, ...]) -> dict[tuple[str, str], dict]:
    """굴뚝·물질별 가장 긴 공백(정상 값이 없는 연속 칸)과 공백 수. 기간 앞·뒤의 공백도 센다. 정상 값이 하나도 없는 굴뚝은 여기 없다(호출한 쪽이 기간 전체로 본다)."""
    where, sp = scope.sql()
    rows = db.query(
        f"""
        WITH st AS ({stacks_sql(where)}), ok AS (
            SELECT st.stack_key, m.item, m.measured_at, lag(m.measured_at) OVER (PARTITION BY st.stack_key, m.item ORDER BY m.measured_at) AS prev
            FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
            WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND m.status_code = 0 AND m.value IS NOT NULL
        ), g AS (
            SELECT stack_key, item, coalesce(prev + interval '30 minutes', %s::timestamp) AS g_from, measured_at AS g_to FROM ok
            WHERE measured_at > coalesce(prev + interval '30 minutes', %s::timestamp)
            UNION ALL
            SELECT stack_key, item, max(measured_at) + interval '30 minutes', %s::timestamp FROM ok GROUP BY stack_key, item
            HAVING max(measured_at) + interval '30 minutes' < %s::timestamp
        )
        SELECT DISTINCT ON (stack_key, item) stack_key, item, g_from, g_to, count(*) OVER (PARTITION BY stack_key, item) AS n
        FROM g ORDER BY stack_key, item, (g_to - g_from) DESC, g_from
        """,
        [*sp, list(items), period.start, period.end, period.start, period.start, period.end, period.end],
    )
    return {(r["stack_key"], r["item"]): {"gap_max": int((r["g_to"] - r["g_from"]) / SLOT), "gap_from": r["g_from"], "gap_to": r["g_to"], "gap_count": int(r["n"])} for r in rows}


def _r(v: float | None, n: int = 2) -> float | None:
    return None if v is None else round(float(v), n)


def _item_of(rec: dict, item: str) -> dict:
    return rec["items"].get(item) or {"n_rows": 0, "n_ok": 0, "max": None, "mean": None, "limit": None, "exceed": 0, "near": 0, "rate": None, "gap_min": None, "last_ok": None, "max_at": None,
                                      "gap_max": 0, "gap_from": None, "gap_to": None, "gap_count": 0}


def _totals(agg: dict[str, dict], item: str, expected: int, among: set[str] | None = None) -> dict:
    """among: 이 물질을 재는 굴뚝 키(주면 수신률 분모를 이 굴뚝들로 — 재지 않는 물질로 수신률이 깎이지 않게, 12-09)."""
    stacks = [s for s in agg.values() if among is None or s["stack_key"] in among]
    n_ok = sum(_item_of(s, item)["n_ok"] for s in stacks)
    maxes = [(_item_of(s, item)["max"], s["subject"]) for s in stacks if _item_of(s, item)["max"] is not None]
    top = max(maxes, key=lambda x: x[0]) if maxes else (None, None)
    exceed = [(_item_of(s, item)["exceed"], s["subject"]) for s in stacks if _item_of(s, item)["exceed"] > 0]
    return {
        "n_ok": n_ok, "rate": round(100 * n_ok / (expected * len(stacks)), 1) if expected and stacks else None, "max": top[0], "max_subject": top[1],
        "rate_raw": 100 * n_ok / (expected * len(stacks)) if expected and stacks else None,  # 문장에서 내림해 보이려면 반올림 전 값이 필요하다
        "exceed_slots": sum(e[0] for e in exceed), "exceed_stacks": len(exceed), "exceed_top": sorted(exceed, key=lambda e: (-e[0], e[1]))[:5],
    }


def _data_since(db: Db) -> datetime | None:
    rows = db.query("SELECT min(measured_at) AS t FROM obs.measurement_30m")
    return rows[0]["t"] if rows else None


def _meta(period: Period, as_of: datetime | None) -> Meta:
    return Meta(period_label=period.label, start=period.start, end=period.end, as_of=as_of)


def _peak(db: Db, keys: list[str], item: str, period: Period, agg: dict[str, dict]) -> dict:
    """가장 높은 정상 값과 그 시각·굴뚝. 같은 값이 여러 칸이면 가장 이른 칸과 그 수(n_same)를 준다.
    반올림한 값으로 DB를 다시 찾지 않는다(자리수가 다르면 못 찾는다): DB 안에서 최댓값과 같은 칸을 고른다."""
    rows = db.query(
        """
        WITH v AS (
            SELECT m.stack_key, m.measured_at, m.value FROM obs.measurement_30m m
            WHERE m.stack_key = ANY(%s) AND m.item = %s AND m.status_code = 0 AND m.value IS NOT NULL AND m.measured_at >= %s AND m.measured_at < %s
        ), top AS (SELECT max(value) AS mv FROM v)
        SELECT v.stack_key, v.measured_at, v.value, (SELECT count(*) FROM v, top WHERE v.value = top.mv) AS n_same
        FROM v, top WHERE v.value = top.mv ORDER BY v.measured_at, v.stack_key LIMIT 1
        """,
        [keys, item, period.start, period.end],
    )
    if not rows:
        return {"value": None, "subject": None, "at": None, "n_same": 0}
    r = rows[0]
    return {"value": _r(r["value"]), "subject": agg[r["stack_key"]]["subject"], "at": r["measured_at"], "n_same": int(r["n_same"])}


# ── 운영 요약 리포트 ──────────────────────────────────────────
def period_report_columns(items: tuple[str, ...] | list[str] = ITEMS) -> list[dict]:
    """굴뚝별 한 줄의 넓은 표(표시 물질만, 12-09). CSV는 csv_columns(7종 전부)."""
    cols = [col("subject", "굴뚝(사업장·번호)")]
    for i in items:
        n, u = ITEM_LABEL[i], unit_of(i)
        cols += [col(f"{i}_max", f"{n} 최고값", u), col(f"{i}_mean", f"{n} 평균", u), col(f"{i}_limit", f"{n} 허용기준", u), col(f"{i}_rate", f"{n} 수신률", "%"),
                 col(f"{i}_exceed", f"{n} 초과 칸 수"), col(f"{i}_gap_min", f"{n} 결측 시간", "분"), col(f"{i}_last_ok", f"{n} 마지막 정상 수신")]
    return cols


def series_for(db: Db, keys: list[str], subjects: dict[str, str], period: Period, items: tuple[str, ...] | list[str] = ITEMS) -> list[dict]:
    """PDF 그래프용 30분 칸 시계열. 굴뚝마다 물질별로 기간의 모든 칸을 차례로 담는다.
    칸: {t, value, ratio_pct, status}. 정상(상태 0)이 아니거나 행이 없으면 value·ratio_pct는 None이다(0으로 채우지 않는다). 행이 없으면 status도 None."""
    if not keys:
        return []
    got = {(r["stack_key"], r["item"], r["measured_at"]): r for r in db.query(
        "SELECT stack_key, item, measured_at, value, ratio_pct, status_code FROM obs.measurement_30m"
        " WHERE stack_key = ANY(%s) AND item = ANY(%s) AND measured_at >= %s AND measured_at < %s",
        [keys, list(items), period.start, period.end],
    )}
    times, t = [], period.start
    while t < period.end:
        times.append(t)
        t += SLOT
    out = []
    for k in keys:
        per_item = {}
        for i in items:
            pts = []
            for t in times:
                r = got.get((k, i, t))
                ok = r is not None and r["status_code"] == 0 and r["value"] is not None
                pts.append({"t": t, "value": _r(r["value"]) if ok else None, "ratio_pct": _r(r["ratio_pct"], 1) if ok and r["ratio_pct"] is not None else None,
                            "status": None if r is None else int(r["status_code"])})
            per_item[i] = pts
        out.append({"stack_key": k, "subject": subjects.get(k, k), "items": per_item})
    return out


def peaks_from_agg(agg: dict[str, dict], items: tuple[str, ...] | list[str] = ITEMS) -> dict:
    """모은 결과에서 물질별 최고값과 그 시각·굴뚝(같은 값이면 가장 이른 시각). 칸 수(n_same)는 알 수 없어 None이다."""
    out = {}
    for i in items:
        cands = [(_item_of(s, i)["max"], _item_of(s, i)["max_at"], s["subject"]) for s in agg.values() if _item_of(s, i)["max"] is not None]
        if not cands:
            out[i] = {"value": None, "subject": None, "at": None, "n_same": 0}
            continue
        top = max(c[0] for c in cands)
        v, at, subject = min((c for c in cands if c[0] == top), key=lambda c: (c[1] or datetime.max, c[2]))
        out[i] = {"value": v, "subject": subject, "at": at, "n_same": None}
    return out


MAX_SHOWN = 2  # 리포트 표·그래프에 넣는 물질 수(12-09 결정: 7종을 계산하고 표시는 2종을 고른다)


def measures(s: dict, s_prev: dict | None, item: str) -> bool:
    """이 굴뚝이 이 물질을 재나: 이번·직전 기간에 이 물질의 행이 있거나, 어느 물질의 행도 없다(자료가 아예 없는 굴뚝은 알 수 없어 넣어 둔다)."""
    recs = [x for x in (s, s_prev) if x]
    if any(_item_of(x, item)["n_rows"] for x in recs):
        return True
    return not any(_item_of(x, i)["n_rows"] for x in recs for i in ALL_ITEMS)


def pick_items(agg: dict[str, dict], agg_prev: dict[str, dict], pollutants: list[str] | None) -> tuple[list[str], list[str], bool]:
    """표시할 물질(최대 2) → (표시, 범위가 재는 물질, 고르기가 필요했나). 말한 물질이 있으면 그것, 재는 물질이 2종 이하면 그것,
    3종 이상인데 말하지 않았으면 NOx·SOx(AI 예측이 있는 물질)로 두고 고르기가 필요했다고 알린다."""
    measured = [i for i in ALL_ITEMS if any(_item_of(x, i)["n_rows"] for x in (*agg.values(), *agg_prev.values()))]
    want = [p for p in dict.fromkeys(pollutants or []) if p in ALL_ITEMS][:MAX_SHOWN]
    if want:
        return want, measured, False
    if len(measured) <= MAX_SHOWN:
        return (measured or list(ITEMS)), measured, False
    base = [i for i in ITEMS if i in measured]
    return [*base, *[i for i in measured if i not in base]][:MAX_SHOWN], measured, True


def period_report(db: Db, scope: Scope, period: Period, as_of: datetime | None, limit: int | None = MAX_ROWS, pollutants: list[str] | None = None) -> ToolResult:
    """원자료에서 바로 계산한 리포트. limit=None이면 모든 굴뚝 행을 담는다(전국 일일 스냅샷: CSV 전체 내려받기용).
    12-09: 물질 7종을 모두 모으고(CSV·표에 없는 물질 요약), 표·그래프·합계는 고른 물질(pollutants, 최대 2)로."""
    agg = _aggregate(db, scope, period, ALL_ITEMS)
    prev = prior_period(period)
    agg_prev = _aggregate(db, scope, prev, ALL_ITEMS)
    shown, _measured, _ask = pick_items(agg, agg_prev, pollutants)
    peaks = {i: _peak(db, list(agg), i, period, agg) for i in shown} if agg else {}
    return assemble(db, scope, period, agg, max(period.slots, 0), prev, agg_prev, max(prev.slots, 0), peaks, as_of, limit, pollutants=pollutants)


def assemble(db: Db, scope: Scope, period: Period, agg: dict[str, dict], expected: int, prev: Period, agg_prev: dict[str, dict], exp_prev: int,
             peaks: dict, as_of: datetime | None, limit: int | None = MAX_ROWS, extra_notices: tuple[str, ...] = (), pollutants: list[str] | None = None) -> ToolResult:
    """굴뚝별·물질별로 모은 결과(agg) → 리포트(섹션 1~6 + 굴뚝별 표). expected는 굴뚝 하나당 있어야 할 칸 수다.
    12-09: agg는 물질 7종까지 담는다. 표·합계·순서·그래프는 표시 물질(its, 최대 2)로, 표시하지 않은 물질은 sections.other_items로(AI 요약·기본 요약 줄 재료)."""
    its, measured, ask = pick_items(agg, agg_prev, pollutants)
    meta = _meta(period, as_of)
    title = f"{scope.label} 운영 요약 리포트"
    cols = period_report_columns(its)
    if not agg:
        return ToolResult("period_report", "empty", title, cols, [], {}, meta, notices=["이 범위에 굴뚝이 없습니다.", *extra_notices])
    # 표시 물질을 재지 않는 굴뚝(다른 물질만 잼)은 표에서 뺀다. 자료가 아예 없는 굴뚝은 알 수 없어 남긴다
    stacks = [s for s in agg.values() if any(measures(s, agg_prev.get(s["stack_key"]), i) for i in its)]
    n_other_only = len(agg) - len(stacks)
    among = {i: {s["stack_key"] for s in agg.values() if measures(s, agg_prev.get(s["stack_key"]), i)} for i in ALL_ITEMS}

    def total_exceed(s: dict) -> int:
        return sum(_item_of(s, i)["exceed"] for i in its)

    def worst_gap(s: dict) -> int:
        return max((_item_of(s, i)["gap_min"] or 0) for i in its if s["stack_key"] in among[i]) if any(s["stack_key"] in among[i] for i in its) else 0

    all_rows = order_rows([_row(s) for s in stacks], its)  # 굴뚝마다 한 줄(합계·CSV·스냅샷용)
    rows, limited = all_rows, False
    if limit is not None:
        rows, limited = shown_rows(all_rows, limit, its)
    by_key = {st["stack_key"]: st for st in stacks}
    ordered = [by_key[r["stack_key"]] for r in all_rows if _row_has_value(r, its)]  # 값이 있는 굴뚝, 표와 같은 순서(그래프 10곳·초과 목록)

    sub = {s["stack_key"]: s for s in stacks}
    per_item = {i: _totals(sub, i, expected, among[i]) for i in its}
    prev_item = {i: _totals(agg_prev, i, exp_prev, among[i]) for i in its}
    no_valid = sorted(s["subject"] for s in stacks if all(_item_of(s, i)["n_ok"] == 0 for i in its))  # 이름순: DB 조회 순서에 기대지 않는다
    gaps_top = sorted(((worst_gap(s), s["subject"]) for s in stacks if worst_gap(s) > 0), key=lambda g: (-g[0], g[1]))[:5]
    exceeding = [s for s in ordered if total_exceed(s) > 0]  # 초과가 많은 순서
    nearing = [s for s in stacks if any(_item_of(s, i).get("near", 0) for i in its)]  # 근접 칸이 하나라도 있는 굴뚝(초과 굴뚝 포함)
    since = _data_since(db)
    in_progress = period.id in IN_PROGRESS or (as_of is not None and period.end > as_of)
    sections = {
        "overview": {"target": scope.label, "single": scope.kind == "stack", "period_label": period.label, "period_start": period.start, "period_end": period.end, "as_of": as_of, "in_progress": in_progress, "n_stacks": len(stacks), "n_listed": len(rows),
                     "expected_slots": expected, "used_slots": {i: per_item[i]["n_ok"] for i in its}, "data_since": since,
                     "n_exceed_stacks": len(exceeding), "exceed_top": [{"subject": s["subject"], **{i: _item_of(s, i)["exceed"] for i in its}} for s in exceeding[:3]]},
        "reception": {"rate": {i: per_item[i]["rate"] for i in its}, "rate_raw": {i: per_item[i]["rate_raw"] for i in its}, "n_no_valid": len(no_valid), "no_valid": no_valid[:10]},
        "peaks": peaks,
        "exceed": {i: {"slots": per_item[i]["exceed_slots"], "hours": per_item[i]["exceed_slots"] * 0.5, "stacks": per_item[i]["exceed_stacks"], "top": per_item[i]["exceed_top"]} for i in its},
        "gaps_top": [{"subject": g[1], "minutes": g[0]} for g in gaps_top],
        "near": {"stacks": len(nearing), "slots": {i: sum(_item_of(s, i).get("near", 0) for s in stacks) for i in its}},
        "change": {"prior_label": prev.label, "items": {i: {"rate_now": per_item[i]["rate"], "rate_prev": prev_item[i]["rate"], "max_now": per_item[i]["max"], "max_prev": prev_item[i]["max"],
                                                           "exceed_now": per_item[i]["exceed_slots"], "exceed_prev": prev_item[i]["exceed_slots"], "n_ok_prev": prev_item[i]["n_ok"],
                                                           "rate_now_raw": per_item[i]["rate_raw"], "rate_prev_raw": prev_item[i]["rate_raw"]} for i in its}},
        "other_items": other_items(agg, [i for i in measured if i not in its], expected, among),
    }
    # 내려받기·인쇄용(결정 2026-12-01): KPI 합계(이번·직전), 직전 기간 대비 열 이름, CSV(7종), 그래프 자료
    prev_rows = [_row(s) for s in agg_prev.values()]
    sections["kpi"] = {"now": kpi_totals(all_rows, expected, len(stacks), its), "prev": kpi_totals(prev_rows, exp_prev, len(agg_prev), its) if agg_prev else None}
    sections["change"]["cols"] = [range_label(period.start, period.end), range_label(prev.start, prev.end)]
    multi = not is_one_day(period)
    csv_all = order_rows([_row(s) for s in agg.values()], its)  # CSV는 모든 굴뚝·7종(표시 물질을 재지 않는 굴뚝도)
    summary: dict = {"sections": sections, "limited": limited, "expected_slots": expected, "csv_columns": csv_columns(multi),
                     "csv_rows": csv_rows(csv_all if limit is None else csv_all[:limit], period, expected), "csv_guide": csv_guide(multi),
                     "items": [{"id": i, "label": ITEM_LABEL[i], "unit": unit_of(i)} for i in its], "items_measured": measured}
    if ask:
        summary["items_choice"] = {"options": measured, "shown": its}  # 3종 이상인데 물질을 말하지 않음: 기본(NOx·SOx)으로 만들고 고를 수 있게 알린다
    top_keys, subjects = [s["stack_key"] for s in ordered[:SERIES_STACKS]], {s["stack_key"]: s["subject"] for s in stacks}
    unit = granularity(period)
    summary["chart"] = {"granularity": unit}
    if period.slots <= SERIES_MAX_SLOTS:
        summary["series"] = series_for(db, top_keys, subjects, period, its)
    else:
        summary["series_omitted"] = True
        summary["chart"]["stacks"] = chart_points(db, top_keys, subjects, period, unit, its)
    res = ToolResult("period_report", "ok", title, cols, rows, summary, meta)
    res.notices += [BASIS_NOTE, LAG_NOTE, DISCLAIMER, *extra_notices]
    if in_progress:
        res.notices.append("진행 중인 기간입니다. 마지막 수신 구간까지의 값이며 기간이 끝나면 바뀝니다.")
    if since is not None and since > period.start:
        res.notices.append(f"운영 DB는 {since.date()}부터 쌓여 있어 이 기간 중 {since.date()} 이후만 자료가 있습니다. 수신률은 기간 전체 칸을 기준으로 해서 낮게 보일 수 있습니다.")
    if limited:
        res.notices.append(f"굴뚝이 많아 초과가 많은 순, 같으면 기준 대비 최고가 높은 순으로 {limit}곳만 표에 보여 드립니다. 위 요약은 모든 굴뚝({len(stacks)}곳)을 기준으로 한 값입니다.")
    if ask:
        res.notices.append(f"이 범위는 물질 {len(measured)}종({', '.join(ITEM_LABEL[i] for i in measured)})을 잽니다. 표·그래프는 {'·'.join(ITEM_LABEL[i] for i in its)}로 만들었고, 다른 물질은 요약과 CSV에 있습니다. 두 물질을 골라 다시 만들 수 있습니다.")
    if n_other_only:
        res.notices.append(f"{'·'.join(ITEM_LABEL[i] for i in its)}을(를) 재지 않는 굴뚝 {n_other_only}곳은 표에서 뺐습니다(CSV에는 있습니다).")
    return res


def other_items(agg: dict[str, dict], items: list[str], expected: int, among: dict[str, set[str]]) -> dict:
    """표에 넣지 않은 물질의 요약(12-09: AI 요약이 맡고, 실패하면 기본 요약 줄): 잰 굴뚝 수·초과 칸·초과 굴뚝(많은 순 3곳)·근접 칸·최고 기준 대비·수신률."""
    out = {}
    for i in items:
        t = _totals(agg, i, expected, among[i])
        pcts = [(_item_of(s, i)["max"] / _item_of(s, i)["limit"] * 100, s["subject"]) for s in agg.values()
                if _item_of(s, i)["max"] is not None and _item_of(s, i)["limit"]]
        top = max(pcts, default=(None, None))
        out[i] = {"label": ITEM_LABEL[i], "unit": unit_of(i), "n_stacks": len(among[i]), "exceed_slots": t["exceed_slots"], "exceed_stacks": t["exceed_stacks"],
                  "exceed_top": [{"subject": e[1], "slots": e[0]} for e in t["exceed_top"][:3]],
                  "near_slots": sum(_item_of(s, i).get("near", 0) for s in agg.values()), "top_pct": None if top[0] is None else round(top[0], 1), "top_subject": top[1],
                  "rate": t["rate"]}
    return out


def other_items_line(other: dict) -> str:
    """표에 넣지 않은 물질의 기본 요약 한 줄(코드). 초과·근접이 있는 물질을 앞에."""
    if not other:
        return ""
    hits = [f"{o['label']} 초과 {o['exceed_slots']}칸(굴뚝 {o['exceed_stacks']}곳" + (f", 가장 많은 곳 {o['exceed_top'][0]['subject']}" if o["exceed_top"] else "") + ")"
            for o in other.values() if o["exceed_slots"]]
    near = [f"{o['label']} 근접 {o['near_slots']}칸" for o in other.values() if not o["exceed_slots"] and o["near_slots"]]
    calm = [o["label"] for o in other.values() if not o["exceed_slots"] and not o["near_slots"]]
    parts = [*hits, *near] + ([f"{'·'.join(calm)}은(는) 초과·근접 없음"] if calm else [])
    return "표에 넣지 않은 물질: " + ", ".join(parts) + "."


def _row_top_pct(r: dict, items: tuple[str, ...] | list[str] = ITEMS) -> float:
    return max((float(r[f"{i}_max"]) / float(r[f"{i}_limit"]) * 100 for i in items if r.get(f"{i}_max") is not None and r.get(f"{i}_limit")), default=-1.0)


def _row_has_value(r: dict, items: tuple[str, ...] | list[str] = ITEMS) -> bool:
    return any(r.get(f"{i}_n_ok") for i in items)


def order_rows(rows: list[dict], items: tuple[str, ...] | list[str] = ITEMS) -> list[dict]:
    """굴뚝 줄 순서(12-09 결정): 초과 칸 많은 순 → 기간 최고 기준 대비 % 높은 순 → 이름. 정상 값이 하나도 없는 굴뚝은 맨 뒤(수신 기록이 많은 = 덜 빈 곳부터).
    전에는 초과 다음이 '값 없는 시간' 순이라 굴뚝 많은 사업장(포스코)은 미수신 굴뚝이 위 40곳·그래프 10곳을 채웠다. items: 표시 물질."""
    def exceed(r: dict) -> int:
        return sum(int(r.get(f"{i}_exceed") or 0) for i in items)

    has = sorted((r for r in rows if _row_has_value(r, items)), key=lambda r: (-exceed(r), -_row_top_pct(r, items), str(r.get("subject"))))
    empty = sorted((r for r in rows if not _row_has_value(r, items)), key=lambda r: (-sum(int(r.get(f"{i}_n_rows") or 0) for i in items), str(r.get("subject"))))
    return [*has, *empty]


def shown_rows(rows: list[dict], limit: int, items: tuple[str, ...] | list[str] = ITEMS) -> tuple[list[dict], bool]:
    """표에 보일 줄: order_rows 순서에서 값 없는 굴뚝은 한 줄로 묶고(대표 = 가장 덜 빈 곳), 앞 limit줄. 묶은 줄은 잘리지 않게 늘 남긴다. → (줄, 잘렸나)"""
    rows = order_rows(rows, items)
    has = [r for r in rows if _row_has_value(r, items)]
    empty = [r for r in rows if not _row_has_value(r, items)]
    tail = []
    if len(empty) == 1:
        tail = [{**empty[0], "no_data": 1}]
    elif empty:
        tail = [{**empty[0], "subject": f"값 없는 굴뚝 {len(empty)}곳(대표 {empty[0]['subject']})", "no_data": len(empty), "no_data_members": [str(r["subject"]) for r in empty]}]
    limited = len(has) + len(tail) > limit
    return [*has[: limit - len(tail)], *tail], limited


def _row(s: dict) -> dict:
    """굴뚝 한 줄. 표에 보이는 열 + 숨은 칸(날짜별 결과를 합치고, CSV·PDF를 만들 때 쓴다)."""
    row: dict = {"subject": s["subject"], "stack_key": s["stack_key"], "site_name": s.get("site_name"), "stack_code": s.get("stack_code")}
    for i in ALL_ITEMS:  # 7종 모두(CSV·다른 물질 고르기). 재지 않는 물질은 빈 값
        m = _item_of(s, i)
        row.update({f"{i}_max": m["max"], f"{i}_mean": m["mean"], f"{i}_limit": m["limit"], f"{i}_rate": m["rate"], f"{i}_exceed": m["exceed"], f"{i}_gap_min": m["gap_min"], f"{i}_last_ok": m["last_ok"],
                    f"{i}_n_ok": m["n_ok"], f"{i}_n_rows": m["n_rows"], f"{i}_n_near": m.get("near", 0), f"{i}_max_at": m["max_at"],
                    f"{i}_gap_max": m.get("gap_max", 0), f"{i}_gap_from": m.get("gap_from"), f"{i}_gap_to": m.get("gap_to"), f"{i}_gap_count": m.get("gap_count", 0)})
    return row


# ── 이번 달 성적표 ────────────────────────────────────────────
def month_card(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """굴뚝별 초과 횟수·넘은 칸 수·최고값·수신률을 이번 기간과 직전 기간(지난달 같은 일수)으로 나란히 보인다."""
    prev = prior_period(period)
    cur, prv = _aggregate(db, scope, period, (item,)), _aggregate(db, scope, prev, (item,))
    title = f"{scope.label} {ITEM_LABEL[item]} {period.label} 성적표"
    cols = [col("subject", "굴뚝"), col("events_now", "초과 횟수"), col("exceed_now", "넘은 칸 수"), col("max_now", "최고값", unit_of(item)), col("rate_now", "수신률", "%"),
            col("events_prev", "비교 기간 초과 횟수"), col("max_prev", "비교 기간 최고값", unit_of(item)), col("rate_prev", "비교 기간 수신률", "%")]
    meta = _meta(period, as_of)
    if not cur:
        return ToolResult("month_card", "empty", title, cols, [], {}, meta, notices=["이 범위에 굴뚝이 없습니다."])
    ev_now, ev_prev = exceed_history(db, scope, item, period, as_of), exceed_history(db, scope, item, prev, as_of)
    n_events = {r["stack_key"]: r["n_events"] for r in ev_now.rows}
    n_events_prev = {r["stack_key"]: r["n_events"] for r in ev_prev.rows}
    stacks = sorted(cur.values(), key=lambda s: (-_item_of(s, item)["exceed"], s["subject"]))
    limited = len(stacks) > MAX_ROWS
    rows = []
    for s in stacks[:MAX_ROWS]:
        m, mp = _item_of(s, item), _item_of(prv.get(s["stack_key"], {"items": {}}), item)
        rows.append({"subject": s["subject"], "stack_key": s["stack_key"], "events_now": n_events.get(s["stack_key"], 0), "exceed_now": m["exceed"], "max_now": m["max"], "rate_now": m["rate"],
                     "events_prev": n_events_prev.get(s["stack_key"], 0), "max_prev": mp["max"], "rate_prev": mp["rate"]})
    tn, tp = _totals(cur, item, max(period.slots, 0)), _totals(prv, item, max(prev.slots, 0))
    res = ToolResult(
        "month_card", "ok", title, cols, rows,
        {"prior_label": prev.label, "n_stacks": len(stacks), "events_now": int(ev_now.summary.get("total_events", 0)), "events_prev": int(ev_prev.summary.get("total_events", 0)),
         "max_now": tn["max"], "max_prev": tp["max"], "rate_now": tn["rate"], "rate_prev": tp["rate"], "rate_now_raw": tn["rate_raw"], "rate_prev_raw": tp["rate_raw"], "limited": limited}, meta,
    )
    res.notices += [BASIS_NOTE, DISCLAIMER]
    since = _data_since(db)
    if since is not None and since > prev.start:
        res.notices.append(f"운영 DB는 {since.date()}부터 쌓여 있어 비교 기간({prev.label})은 자료가 없거나 일부만 있습니다.")
    if limited or ev_now.summary.get("limited"):
        res.notices.append(f"굴뚝이 많아 초과가 많은 순서로 {MAX_ROWS}곳만 보여 드립니다.")
    return res


# ── 민원 대응 한 장 ───────────────────────────────────────────
def complaint_sheet(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """사업장의 굴뚝별 값·기준·자료 상태·출처 시각. 판정이나 원인 설명은 하지 않는다."""
    if scope.kind != "site":
        raise ValueError("사업장 하나를 정해야 합니다.")
    agg = _aggregate(db, scope, period, (item,))
    title = f"{scope.label} {ITEM_LABEL[item]} 민원 대응 자료"
    meta = _meta(period, as_of)
    cols = [col("subject", "굴뚝"), col("peak_value", "최고값", unit_of(item)), col("peak_at", "최고값 시각"), col("limit", "허용기준", unit_of(item)), col("peak_ratio_pct", "기준 대비 최고", "%"),
            col("n_ok", "정상 칸"), col("n_excluded", "상태로 빠진 칸"), col("n_missing", "행 없음 칸"), col("last_ok", "마지막 정상 수신")]
    if not agg:
        return ToolResult("complaint", "empty", title, cols, [], {}, meta, notices=["이 사업장에 연결된 굴뚝이 없습니다."])
    keys = list(agg)
    peaks = {r["stack_key"]: r for r in db.query(
        """
        SELECT DISTINCT ON (m.stack_key) m.stack_key, m.measured_at, m.value, m.ratio_pct FROM obs.measurement_30m m
        WHERE m.stack_key = ANY(%s) AND m.item = %s AND m.status_code = 0 AND m.value IS NOT NULL AND m.measured_at >= %s AND m.measured_at < %s
        ORDER BY m.stack_key, m.value DESC, m.measured_at
        """,
        [keys, item, period.start, period.end],
    )}
    reasons: dict[str, int] = {}
    for r in db.query(
        """
        SELECT c.display_ko AS reason, count(*) AS n FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
        WHERE m.stack_key = ANY(%s) AND m.item = %s AND m.status_code <> 0 AND m.measured_at >= %s AND m.measured_at < %s GROUP BY 1 ORDER BY n DESC
        """,
        [keys, item, period.start, period.end],
    ):
        reasons[r["reason"]] = int(r["n"])
    expected = max(period.slots, 0)
    rows = []
    for s in sorted(agg.values(), key=lambda s: s["subject"]):
        m, pk = _item_of(s, item), peaks.get(s["stack_key"])
        rows.append({"subject": s["subject"], "stack_key": s["stack_key"], "peak_value": _r(pk["value"]) if pk else None, "peak_at": pk["measured_at"] if pk else None, "limit": m["limit"],
                     "peak_ratio_pct": _r(pk["ratio_pct"], 1) if pk else None, "n_ok": m["n_ok"], "n_excluded": m["n_rows"] - m["n_ok"], "n_missing": max(expected - m["n_rows"], 0), "last_ok": m["last_ok"]})
    res = ToolResult("complaint", "ok", title, cols, rows,
                     {"site": scope.label, "expected_slots": expected, "excluded_reasons": reasons, "as_of": as_of, "in_progress": period.id in IN_PROGRESS}, meta)
    res.notices += ["굴뚝별 값은 정상 수신 칸의 30분 평균치이고, 상태 코드로 빠진 칸과 행이 없는 칸은 값에 넣지 않았습니다.", LAG_NOTE, DISCLAIMER]
    return res


__all__ = ["complaint_sheet", "month_card", "period_report", "period_report_columns", "prior_period"]
