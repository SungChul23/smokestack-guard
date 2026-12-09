"""리포트 기간 처리(spec 322, 결정 2026-12-01).

- 큰 범위(전국·지역·즐겨찾기)는 하루 단위 결과(일일 스냅샷)를 날짜별로 합친다. 예: '전국 6주'는 하루치 42개를 더한다.
  · 칸 수·초과 칸·결측 시간은 더하고, 최고값은 날짜별 최고값 중 큰 것(같으면 가장 이른 시각), 평균은 정상 칸 수로 가중평균한다.
  · 스냅샷이 없는 날(배치가 안 돈 날)과 진행 중인 오늘은 원자료에서 그 구간을 한 번에 계산해 메운다(숫자는 같고 느릴 수 있다).
  · 시간대(하루 중 몇 시~몇 시)는 받지 않는다: 스냅샷이 하루 단위이고, 큰 범위에서 시간을 자를 이유가 약하다.
- 굴뚝 하나·사업장 하나는 원자료를 바로 읽는다. 날짜와 시각(30분 단위)을 자유롭게 받는다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app.tools.core import ALL_ITEMS, SLOT, Db, Period, Scope, ToolResult, _slots
from app.tools.queries import MAX_ROWS
from app.tools.report import (
    _aggregate,
    _item_of,
    _r,
    assemble,
    peaks_from_agg,
    pick_items,
    prior_period,
)
from app.tools.report_snapshot import load

MAX_DAYS = 92  # 한 번에 볼 수 있는 가장 긴 기간(약 3달)
DAY = timedelta(days=1)
DAY_SLOTS = 48


class RangeError(ValueError):
    """기간 칸이 잘못됐다. 사용자에게 보일 문장을 담는다."""


# ── 기간 만들기 ───────────────────────────────────────────────
def _hhmm(text: str, *, end: bool) -> timedelta:
    t = str(text or ("24:00" if end else "00:00")).strip()
    try:
        h, m = (int(x) for x in t.split(":"))
    except ValueError as e:
        raise RangeError("시각은 HH:MM으로 주십시오(예: 09:00).") from e
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m) or (h == 24 and not end):
        raise RangeError("시각은 30분 단위(00:00 ~ 24:00)로 주십시오.")
    # 30분 칸에 맞춘다: 시작은 그 칸의 처음으로, 끝은 그 칸을 덮도록 올림(12-07 운영: '12시 NOx'를 모델이 12:00~12:59로 줘서 오류)
    minutes = h * 60 + m
    minutes = -(-minutes // 30) * 30 if end else minutes // 30 * 30
    return timedelta(minutes=min(minutes, 24 * 60))


def _day(text: object, what: str) -> date:
    try:
        return text if isinstance(text, date) else date.fromisoformat(str(text))
    except ValueError as e:
        raise RangeError(f"{what}는 YYYY-MM-DD로 주십시오.") from e


def range_period(date_from: object, date_to: object, time_from: object, time_to: object, now: datetime, as_of: datetime | None) -> Period:
    """기간 지정: date_from의 time_from부터 date_to의 time_to까지(끝은 포함하지 않는다). 아직 오지 않은 칸은 빼고 자른다."""
    d1, d2 = _day(date_from, "시작 날짜"), _day(date_to, "끝 날짜")
    start = datetime.combine(d1, datetime.min.time()) + _hhmm(str(time_from or "00:00"), end=False)
    end = datetime.combine(d2, datetime.min.time()) + _hhmm(str(time_to or "24:00"), end=True)
    if end <= start:
        raise RangeError("끝이 시작보다 뒤여야 합니다.")
    if end - start > MAX_DAYS * DAY:
        raise RangeError(f"한 번에 볼 수 있는 기간은 {MAX_DAYS}일까지입니다.")
    if start >= (as_of + SLOT if as_of else now):
        raise RangeError("아직 자료가 없는 시각입니다.")
    whole = start.time() == datetime.min.time() and end.time() == datetime.min.time()
    if whole:
        n = (end - start) // DAY
        label = f"{d1} 하루" if n == 1 else f"{d1} ~ {(end - DAY).date()} ({n}일)"
    else:
        label = f"{start:%Y-%m-%d %H:%M} ~ {end:%Y-%m-%d %H:%M}"
    cap = as_of + SLOT if as_of else now
    end = min(end, cap)
    return Period("range", label, start, end, _slots(start, end))


# ── 날짜별 결과 합치기 ────────────────────────────────────────
def _scope_keys(db: Db, scope: Scope) -> set[str] | None:
    if scope.kind == "national":
        return None
    where, sp = scope.sql()
    return {r["stack_key"] for r in db.query(f"SELECT s.stack_key FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}", sp)}


def _add(acc: dict, key: str, subject: str, item: str, n_rows: int, n_ok: int, mean: float | None, mx: float | None, mx_at: datetime | None, exceed: int, limit: float | None, last_ok: datetime | None,
         near: int = 0, gap: tuple = (0, None, None, 0), names: tuple = (None, None)) -> None:
    """하루치(또는 원자료로 메운 구간) 하나를 더한다. 공백은 날짜마다 따로 센 것 중 가장 긴 것을 남기고(날짜 경계를 넘는 공백은 나뉜다), 공백 수는 더한다."""
    rec = acc.setdefault(key, {"stack_key": key, "subject": subject, "items": {}})
    if names[0] and not rec.get("site_name"):
        rec["site_name"], rec["stack_code"] = names
    a = rec["items"].setdefault(item, {"n_rows": 0, "n_ok": 0, "sum": 0.0, "max": None, "max_at": None, "exceed": 0, "near": 0, "limit": None, "last_ok": None,
                                       "gap_max": 0, "gap_from": None, "gap_to": None, "gap_count": 0})
    g_max, g_from, g_to, g_n = gap
    if (g_max or 0) > a["gap_max"]:
        a["gap_max"], a["gap_from"], a["gap_to"] = int(g_max), g_from, g_to
    a["gap_count"] += int(g_n or 0)
    a["n_rows"] += n_rows
    a["n_ok"] += n_ok
    if mean is not None and n_ok:
        a["sum"] += mean * n_ok
    if mx is not None and (a["max"] is None or mx > a["max"] or (mx == a["max"] and mx_at is not None and (a["max_at"] is None or mx_at < a["max_at"]))):
        a["max"], a["max_at"] = mx, mx_at
    a["exceed"] += exceed
    a["near"] += near
    if limit is not None:
        a["limit"] = limit  # 뒤 날짜의 값이 앞을 덮는다(가장 최근 허용기준)
    if last_ok is not None and (a["last_ok"] is None or last_ok > a["last_ok"]):
        a["last_ok"] = last_ok


def _from_row(acc: dict, row: dict, keys: set[str] | None) -> None:
    if keys is not None and row["stack_key"] not in keys:
        return
    for i in ALL_ITEMS:  # 12-09: 7종(예전 스냅샷은 NOx·SOx 칸만 있어 다른 물질은 '행 없음'으로 더해진다)
        n_ok = row.get(f"{i}_n_ok")
        if n_ok is None:  # 예전 스냅샷: 결측 시간으로 되돌린다(하루 48칸)
            gap = row.get(f"{i}_gap_min")
            n_ok = DAY_SLOTS - gap // 30 if gap is not None else 0
        n_rows = row.get(f"{i}_n_rows")
        if n_rows is None:  # 예전 스냅샷: 수신률이 비어 있으면 행이 없던 날이다
            n_rows = 0 if row.get(f"{i}_rate") is None else max(int(n_ok), 1)
        _add(acc, row["stack_key"], row["subject"], i, int(n_rows), int(n_ok), row.get(f"{i}_mean"), row.get(f"{i}_max"), row.get(f"{i}_max_at"), int(row.get(f"{i}_exceed") or 0), row.get(f"{i}_limit"), row.get(f"{i}_last_ok"), int(row.get(f"{i}_n_near") or 0),
             (row.get(f"{i}_gap_max") or 0, row.get(f"{i}_gap_from"), row.get(f"{i}_gap_to"), row.get(f"{i}_gap_count") or 0), (row.get("site_name"), row.get("stack_code")))
    acc.setdefault(row["stack_key"], {"stack_key": row["stack_key"], "subject": row["subject"], "items": {}})


def _from_agg(acc: dict, agg: dict[str, dict]) -> None:
    for key, rec in agg.items():
        acc.setdefault(key, {"stack_key": key, "subject": rec["subject"], "items": {}})
        for i in ALL_ITEMS:
            m = _item_of(rec, i)
            _add(acc, key, rec["subject"], i, m["n_rows"], m["n_ok"], m["mean"], m["max"], m["max_at"], m["exceed"], m["limit"], m["last_ok"], m.get("near", 0),
                 (m.get("gap_max", 0), m.get("gap_from"), m.get("gap_to"), m.get("gap_count", 0)), (rec.get("site_name"), rec.get("stack_code")))


def merge(db: Db, scope: Scope, period: Period, now: datetime) -> tuple[dict[str, dict], int, int, int]:
    """기간을 날짜별로 합친다 → (굴뚝별 결과, 굴뚝 하나당 칸 수, 스냅샷을 쓴 날 수, 원자료로 메운 날 수)."""
    keys = _scope_keys(db, scope)
    today0 = datetime.combine(now.date(), datetime.min.time())
    acc: dict[str, dict] = {}
    used = filled = 0
    gap_start: datetime | None = None
    day = datetime.combine(period.start.date(), datetime.min.time())

    def fill(a: datetime, b: datetime) -> None:  # 스냅샷이 없는 구간은 원자료로 한 번에
        b = min(b, period.end)
        if b > a:
            _from_agg(acc, _aggregate(db, scope, Period("fill", "", a, b, _slots(a, b)), ALL_ITEMS))

    while day < period.end:
        snap = load(db, day) if day < today0 and day >= period.start and day + DAY <= period.end else None
        if snap is None:
            gap_start = gap_start or max(day, period.start)
            filled += 1
        else:
            if gap_start is not None:
                fill(gap_start, day)
                gap_start = None
            for row in snap.rows:
                _from_row(acc, row, keys)
            used += 1
        day += DAY
    if gap_start is not None:
        fill(gap_start, period.end)
    expected = max(period.slots, 0)
    out: dict[str, dict] = {}
    for key, rec in acc.items():
        items = {}
        for i, a in rec["items"].items():
            if a["n_rows"] == 0:  # 기간 내내 행이 하나도 없던 물질: 0이 아니라 '없음'으로 둔다(원자료 리포트와 같다)
                continue
            items[i] = {"n_rows": a["n_rows"], "n_ok": a["n_ok"], "max": _r(a["max"]), "mean": _r(a["sum"] / a["n_ok"]) if a["n_ok"] else None, "limit": a["limit"], "exceed": a["exceed"], "near": a["near"],
                        "rate": round(100 * a["n_ok"] / expected, 1) if expected else None, "gap_min": max(expected - a["n_ok"], 0) * 30, "last_ok": a["last_ok"], "max_at": a["max_at"],
                        "gap_max": a["gap_max"], "gap_from": a["gap_from"], "gap_to": a["gap_to"], "gap_count": a["gap_count"]}
        out[key] = {"stack_key": key, "subject": rec["subject"], "site_name": rec.get("site_name"), "stack_code": rec.get("stack_code"), "items": items}
    return out, expected, used, filled


def merged_report(db: Db, scope: Scope, period: Period, now: datetime, as_of: datetime | None, limit: int | None = MAX_ROWS, pollutants: list[str] | None = None) -> ToolResult:
    """큰 범위 리포트: 날짜별 결과를 합친다. 비교 기간도 같은 방식이다."""
    agg, expected, used, filled = merge(db, scope, period, now)
    prev = prior_period(period)
    agg_prev, exp_prev, _, _ = merge(db, scope, prev, now)
    notes = [f"하루 단위 결과를 합친 값입니다(스냅샷 {used}일" + (f", 원자료로 바로 계산 {filled}일" if filled else "") + ")."]
    if filled and used == 0 and filled > 7:
        notes.append("일일 배치 결과가 아직 없어 원자료에서 바로 계산했습니다. 기간이 길면 느릴 수 있습니다.")
    shown = pick_items(agg, agg_prev, pollutants)[0]
    return assemble(db, scope, period, agg, expected, prev, agg_prev, exp_prev, peaks_from_agg(agg, shown), as_of, limit, tuple(notes), pollutants=pollutants)


def is_big(scope: Scope) -> bool:
    """큰 범위: 날짜별 결과를 합친다(시간대 조정 없음)."""
    return scope.kind in ("national", "region", "sites")
