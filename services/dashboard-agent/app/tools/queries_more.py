"""카드 경로 전용 조회 4개: 비교(compare) · 밤새 변화(overnight) · 같은 지역 위치(region_compare) · 측정기 이상 단서(device_suspect).

모두 읽기 전용이고, 기존 규칙을 그대로 따른다(queries.py 머리말): 정상 관측(상태 0)만으로 계산하고, 값이 없는 칸은 0이 아니라 "없음"으로 둔다.
판정은 하지 않는다: 비교는 숫자의 차이만, 지역 비교는 위치만, 측정기 이상은 '단서'만 보여 준다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median

from app.tools.core import (
    EXCEED_SQL,
    ITEM_LABEL,
    SLOT,
    Db,
    Period,
    Scope,
    ToolResult,
    col,
    is_exceed,
    stack_label,
    unit_of,
)
from app.tools.queries import FROM_VALID, MAX_ROWS, _check_item, _meta, _round, stack_value

CMP_MEASURES = {"mean": "평균", "max": "최댓값", "min": "최솟값"}
SINCE = {"evening": "어제 저녁 6시 이후", "midnight": "오늘 0시 이후", "h6": "최근 6시간"}
FLAT_SLOTS = 12  # 같은 값이 이 칸 수(6시간) 이상 이어지면 단서로 본다
STATUS_MIN = 4  # 상태 코드로 빠진 칸이 이 수 이상이고 이전 같은 길이 기간의 2배 이상이면 단서로 본다
MIN_PEERS = 3  # 같은 지역 비교는 비교 대상(자기 포함)이 이 수 이상이어야 의미가 있다


# ── 비교 ──────────────────────────────────────────────────────
def _cmp_title(sa: Scope, sb: Scope, item: str, measure: str) -> str:
    """제목에 대상 이름(12-04 점검: 'NOx 평균 비교'만 나와 어느 굴뚝인지 몰랐다). 같은 굴뚝 두 기간이면 이름 하나, 두 굴뚝이면 'A vs B'."""
    who = sa.label if sa.label == sb.label else f"{sa.label} vs {sb.label}"
    return f"{who} {ITEM_LABEL[item]} {CMP_MEASURES[measure]} 비교"


def compare_values(db: Db, item: str, measure: str, a: tuple[Scope, Period], b: tuple[Scope, Period], as_of: datetime | None) -> ToolResult:
    """A와 B 두 값(굴뚝·기간 조합)을 같은 집계로 나란히 보인다. 차이는 B − A다."""
    _check_item(item)
    if measure not in CMP_MEASURES:
        raise ValueError(f"지원하지 않는 집계입니다: {measure}")
    rows, vals, notices = [], {}, []
    for tag, (scope, period) in (("A", a), ("B", b)):
        r = stack_value(db, scope, item, period, measure, as_of)
        s = r.summary
        v = s.get("value") if r.status == "ok" else None
        vals[tag] = v
        rows.append({"label": tag, "subject": r.title, "period": period.label, "value": v, "ratio_pct": s.get("ratio_pct") if r.status == "ok" else None,
                     "n_used": s.get("n_used", 0), "n_excluded": s.get("n_excluded", 0)})
        if r.status != "ok":
            notices.append(f"{tag}({period.label})는 정상 숫자 관측이 없어 값을 계산하지 못했습니다.")
    diff = None if vals["A"] is None or vals["B"] is None else round(vals["B"] - vals["A"], 2)
    diff_pct = None if diff is None or not vals["A"] else round(100 * diff / vals["A"], 1)
    summary = {"measure": measure, "value_a": vals["A"], "value_b": vals["B"], "diff": diff, "diff_pct": diff_pct, "same_target": a[0].stack_key == b[0].stack_key}
    res = ToolResult(
        "compare", "ok" if any(v is not None for v in vals.values()) else "empty", _cmp_title(a[0], b[0], item, measure),
        [col("label", "구분"), col("subject", "굴뚝"), col("period", "기간"), col("value", CMP_MEASURES[measure], unit_of(item)), col("ratio_pct", "기준 대비", "%"), col("n_used", "사용"), col("n_excluded", "제외")],
        rows, summary, _meta(item, None, as_of), notices=notices,
    )
    res.meta.period_label = a[1].label if a[1].label == b[1].label else f"{a[1].label} 대 {b[1].label}"  # 기록·기준 문장이 쓴다(12-07: 'A와 B'로만 남았다)
    return res


# ── 밤새 변화 ─────────────────────────────────────────────────
def overnight_window(since: str, now: datetime, as_of: datetime | None) -> tuple[datetime, datetime]:
    """기준 시점 → [시작, 끝). 끝은 최신 자료 칸 다음(없으면 지금), 자료가 지금보다 앞서지는 않는다."""
    if since not in SINCE:
        raise ValueError(f"지원하지 않는 기준 시점입니다: {since}")
    end = min(as_of + SLOT, now) if as_of else now
    today0 = datetime.combine(now.date(), datetime.min.time())
    start = {"evening": today0 - timedelta(hours=6), "midnight": today0, "h6": end - timedelta(hours=6)}[since]
    return start, end


def overnight(db: Db, scope: Scope, item: str, since: str, start: datetime, end: datetime, as_of: datetime | None) -> ToolResult:
    """창(start~end) 전후를 비교해 굴뚝별 변화를 센다.
    - 새로 초과: 창 시작 직전 마지막 정상 값이 기준 미만(또는 없음)이었는데 창 안에 기준 이상인 칸이 있다.
    - 기준 아래로 내려옴: 직전 마지막 정상 값이 기준 이상이었는데 창의 가장 최근 정상 값은 기준 미만이다.
    - 새로 미수신: 직전에는 정상 값이 있었는데 창 안에는 정상 값이 한 번도 없다.
    """
    _check_item(item)
    where, sp = scope.sql()
    stacks = db.query(f"SELECT s.stack_key, s.stack_code, si.display_name FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}", sp)
    meta = _meta(item, None, as_of)
    meta.period_label, meta.start, meta.end = f"{start:%m-%d %H:%M} ~ {end:%m-%d %H:%M}", start, end
    cols = [col("subject", "굴뚝"), col("event", "변화"), col("before_pct", "직전 기준 대비", "%"), col("now_pct", "가장 최근 기준 대비", "%"), col("first_exceed", "처음 넘은 시각")]
    if not stacks:
        return ToolResult("overnight", "empty", f"{scope.label} {ITEM_LABEL[item]} 밤새 변화", cols, [], {}, meta, notices=["이 범위에 굴뚝이 없습니다."])
    keys = [s["stack_key"] for s in stacks]
    before = {r["stack_key"]: r for r in db.query(
        """
        SELECT DISTINCT ON (v.stack_key) v.stack_key, v.ratio_pct FROM obs.v_valid_measurement v
        WHERE v.stack_key = ANY(%s) AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL
        ORDER BY v.stack_key, v.measured_at DESC
        """,
        [keys, item, start - timedelta(hours=24), start],
    )}
    win = {r["stack_key"]: r for r in db.query(
        f"""
        SELECT v.stack_key, count(*) AS n, max(v.ratio_pct) AS max_ratio, min(v.measured_at) FILTER (WHERE v.ratio_pct {EXCEED_SQL}) AS first_exceed
        FROM obs.v_valid_measurement v
        WHERE v.stack_key = ANY(%s) AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL
        GROUP BY v.stack_key
        """,
        [keys, item, start, end],
    )}
    latest = {r["stack_key"]: r["ratio_pct"] for r in db.query(
        """
        SELECT DISTINCT ON (v.stack_key) v.stack_key, v.ratio_pct FROM obs.v_valid_measurement v
        WHERE v.stack_key = ANY(%s) AND v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL
        ORDER BY v.stack_key, v.measured_at DESC
        """,
        [keys, item, start, end],
    )}
    order = {"새로 초과": 0, "기준 아래로 내려옴": 1, "새로 미수신": 2}
    events: list[dict] = []
    for s in stacks:
        k = s["stack_key"]
        b = before.get(k)
        w = win.get(k)
        was_over = b is not None and is_exceed(b["ratio_pct"])
        ev = None
        if b is not None and w is None:
            ev = "새로 미수신"
        elif w is not None and is_exceed(w["max_ratio"]) and not was_over:
            ev = "새로 초과"
        elif was_over and w is not None and latest.get(k) is not None and not is_exceed(latest[k]):
            ev = "기준 아래로 내려옴"
        if ev:
            events.append({"subject": f"{s['display_name']} 굴뚝 {s['stack_code']}", "stack_key": k, "event": ev, "before_pct": _round(b["ratio_pct"], 1) if b else None,
                           "now_pct": _round(latest.get(k), 1), "first_exceed": w["first_exceed"] if w else None})
    events.sort(key=lambda e: (order[e["event"]], -(e["now_pct"] or 0), e["stack_key"]))
    counts = {k: sum(e["event"] == k for e in events) for k in order}
    limited = len(events) > MAX_ROWS
    res = ToolResult(
        "overnight", "ok", f"{scope.label} {ITEM_LABEL[item]} 밤새 변화", cols, events[:MAX_ROWS],
        {"since": since, "since_label": SINCE[since], "n_stacks": len(stacks), "counts": counts, "limited": limited}, meta,
    )
    if limited:
        res.notices.append(f"변화가 있는 굴뚝이 많아 {MAX_ROWS}곳만 보여 드립니다.")
    if any(b is None for b in (before.get(s["stack_key"]) for s in stacks)):
        res.notices.append("시작 직전 24시간에 정상 값이 없던 굴뚝은 '직전 상태 없음'으로 보고, 창 안에서 기준을 넘으면 새로 초과로 셉니다.")
    return res


# ── 같은 지역 위치 ────────────────────────────────────────────
def position_in(values: list[float], mine: float) -> dict:
    """값들(자기 포함) 속에서 mine의 위치. rank 1 = 기준 대비가 가장 높은 쪽(좋고 나쁨을 뜻하지 않는다)."""
    ordered = sorted(values, reverse=True)
    return {"rank": ordered.index(mine) + 1, "n": len(values), "median": round(median(values), 1), "min": round(min(values), 1), "max": round(max(values), 1)}


def region_compare(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """사업장 하나가 같은 시·군·구(사업장이 적으면 시·도) 안에서 기준 대비 평균의 어디에 있는지. 우열을 단정하지 않는다."""
    _check_item(item)
    if scope.kind != "site" or len(scope.site_ids) != 1:
        raise ValueError("사업장 하나를 정해야 합니다.")
    site = db.query("SELECT site_id, display_name, region_sido, region_sigungu FROM ref.site WHERE site_id = %s", [scope.site_ids[0]])
    meta = _meta(item, period, as_of)
    title = f"{scope.label} {ITEM_LABEL[item]} 같은 지역 안의 위치"
    if not site or not site[0]["region_sido"]:
        return ToolResult("region_compare", "empty", title, meta=meta, notices=["이 사업장의 지역 정보가 자료에 없어 비교할 수 없습니다."])
    me = site[0]

    def peers(level_where: str, params: list) -> list[dict]:
        return db.query(
            f"""
            SELECT si.site_id, si.display_name, avg(v.ratio_pct) AS mean_ratio, count(DISTINCT s.stack_key) AS n_stacks
            {FROM_VALID}
            WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL AND {level_where}
            GROUP BY si.site_id, si.display_name
            """,
            [item, period.start, period.end, *params],
        )

    level, region = "시·군·구", f"{me['region_sido']} {me['region_sigungu'] or ''}".strip()
    rows = peers("si.region_sido = %s AND si.region_sigungu = %s", [me["region_sido"], me["region_sigungu"]]) if me["region_sigungu"] else []
    if len(rows) < MIN_PEERS:
        level, region = "시·도", me["region_sido"]
        rows = peers("si.region_sido = %s", [me["region_sido"]])
    if not any(r["site_id"] == me["site_id"] for r in rows):
        return ToolResult("region_compare", "empty", title, meta=meta, notices=["이 기간에는 이 사업장의 정상 숫자 관측이 없어 위치를 계산하지 못했습니다."])
    vals = [float(r["mean_ratio"]) for r in rows]
    mine = float(next(r["mean_ratio"] for r in rows if r["site_id"] == me["site_id"]))
    pos = position_in(vals, mine)
    out = [{"rank": i, "subject": r["display_name"] + ("  ← 이 사업장" if r["site_id"] == me["site_id"] else ""), "mean_ratio_pct": _round(r["mean_ratio"], 1), "n_stacks": int(r["n_stacks"])}
           for i, r in enumerate(sorted(rows, key=lambda r: (-float(r["mean_ratio"]), r["site_id"])), start=1)][:MAX_ROWS]
    res = ToolResult(
        "region_compare", "ok", title, [col("rank", "순서(기준 대비 평균이 높은 쪽부터)"), col("subject", "사업장"), col("mean_ratio_pct", "기준 대비 평균", "%"), col("n_stacks", "굴뚝 수")], out,
        {"region": region, "level": level, "mine_pct": round(mine, 1), "few": len(rows) < MIN_PEERS, **pos}, meta,
    )
    if len(rows) < MIN_PEERS:
        res.notices.append(f"{region}에는 이 기간 정상 값이 있는 사업장이 {len(rows)}곳뿐이라 비교가 의미 있게 나오지 않습니다.")
    if level == "시·도":
        res.notices.append("같은 시·군·구에 비교할 사업장이 적어 시·도 단위로 넓혀 비교했습니다.")
    return res


# ── 측정기 이상 단서 ──────────────────────────────────────────
def _longest_run(points: list[tuple[datetime, float]], want: float | None = None) -> tuple[int, float | None, datetime | None, datetime | None]:
    """연속한 30분 칸에서 같은 값이 가장 길게 이어진 구간: (칸 수, 값, 시작, 마지막). want가 있으면 그 값만 센다."""
    best = (0, None, None, None)
    run_n, run_v, run_from, prev_t = 0, None, None, None
    for t, v in points:
        if run_n and prev_t is not None and t - prev_t == SLOT and v == run_v:
            run_n += 1
        else:
            run_n, run_v, run_from = 1, v, t
        prev_t = t
        if (want is None or v == want) and run_n > best[0]:
            best = (run_n, run_v, run_from, t)
    return best


def device_suspect(db: Db, scope: Scope, item: str, period: Period, as_of: datetime | None) -> ToolResult:
    """굴뚝 하나의 측정기 이상 단서 4가지를 점검한다. 이상 여부를 판정하지 않는다."""
    _check_item(item)
    if scope.kind != "stack":
        raise ValueError("굴뚝 하나를 정해야 합니다.")
    p = [scope.stack_key, item]
    rows = db.query("SELECT measured_at, value, status_code, ratio_pct FROM obs.measurement_30m WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s ORDER BY measured_at", [*p, period.start, period.end])
    length = period.end - period.start
    prev_excluded = db.query("SELECT count(*) AS n FROM obs.measurement_30m WHERE stack_key = %s AND item = %s AND measured_at >= %s AND measured_at < %s AND status_code <> 0", [*p, period.start - length, period.start])[0]["n"]
    valid = [(r["measured_at"], float(r["value"])) for r in rows if r["status_code"] == 0 and r["value"] is not None]
    meta = _meta(item, period, as_of)
    title = f"{stack_label(db, scope.stack_key or '')} {ITEM_LABEL[item]} 측정기 이상 단서"
    if not valid:
        return ToolResult("device_suspect", "empty", title, meta=meta, notices=["이 기간에는 정상 숫자 관측이 없어 점검할 값이 없습니다."])
    cur_excluded = sum(1 for r in rows if r["status_code"] != 0)
    n_ext = sum(1 for r in rows if r["status_code"] == 0 and r["ratio_pct"] is not None and r["ratio_pct"] > 200)
    flat_n, flat_v, flat_from, flat_to = _longest_run(valid)
    zero_n, _, zero_from, zero_to = _longest_run(valid, want=0.0)
    checks = []

    def add(name: str, flagged: bool, detail: str) -> None:
        checks.append({"check": name, "result": "확인 필요" if flagged else "단서 없음", "detail": detail, "flagged": flagged})

    span = lambda a, b: f"{a:%m-%d %H:%M} ~ {b:%m-%d %H:%M}"  # noqa: E731
    flat_flag = flat_n >= FLAT_SLOTS and flat_v != 0
    add("같은 값이 이어짐", flat_flag, f"가장 길게 같은 값이 이어진 구간은 {flat_v:g} {unit_of(item)}으로 {flat_n}칸({flat_n * 30}분), {span(flat_from, flat_to)}입니다. 기준은 {FLAT_SLOTS}칸(6시간) 이상입니다.")
    add("0이 이어짐", zero_n >= FLAT_SLOTS, f"0 값이 가장 길게 이어진 구간은 {zero_n}칸입니다." + (f" ({span(zero_from, zero_to)})" if zero_n else "") + f" 기준은 {FLAT_SLOTS}칸 이상입니다.")
    add("상태 코드로 빠진 칸", cur_excluded >= STATUS_MIN and cur_excluded >= 2 * prev_excluded, f"이 기간 {cur_excluded}칸, 바로 앞 같은 길이 기간 {prev_excluded}칸입니다. 기준은 {STATUS_MIN}칸 이상이면서 앞 기간의 2배 이상입니다.")
    add("기준의 200%를 넘는 극단값", n_ext >= 1, f"기준의 200%를 넘는 칸이 {n_ext}칸입니다.")
    n_flags = sum(c["flagged"] for c in checks)
    res = ToolResult(
        "device_suspect", "ok", title, [col("check", "점검"), col("result", "결과"), col("detail", "내용")], checks,
        {"n_flags": n_flags, "n_checks": len(checks), "n_valid": len(valid), "n_excluded": cur_excluded, "prev_excluded": int(prev_excluded)}, meta,
    )
    res.notices.append("이 점검은 이상 여부를 판정하지 않고 확인할 단서만 보여 줍니다. 측정기 이상은 현장 확인이 필요합니다.")
    return res
