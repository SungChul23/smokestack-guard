"""운영 요약 리포트의 내려받기·인쇄용 자료(spec 322, 결정 2026-12-01: PDF·CSV 개선안 채택).

- CSV: 공통 열 + 물질 7종 × 9열(12-09, 그 굴뚝이 재지 않는 물질은 빈칸). 예전 33열은 NOx·SOx 2종일 때. 여러 날이면 '기준일' 대신 '기간 시작'·'기간 끝'(34열).
  값은 모두 글자로 만든다(엑셀용): 기준대비·수신률은 소수 1자리 내림, ppm은 소수 1자리, 값 없음은 빈칸, 시각은 YYYY-MM-DD HH:MM.
- 그래프 자료: 3일 이하는 30분 칸(summary.series), 4~31일은 날짜별, 그보다 길면 주별(상위 10곳).
- 직전 기간 대비 표의 열 이름(날짜 범위)과 KPI용 합계(이번·직전).
정의는 개선안 렌더러(REPORT_REDESIGN.md)를 따른다. 굴뚝 하나의 '값 없는 칸'·'수신률'은 물질 중 더 나쁜 쪽으로 본다(렌더러는 NOx 기준).
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from app.tools.core import ALL_ITEMS, EXCEED_SQL, ITEM_LABEL, ITEMS, SLOT, Db, Period, unit_of

GAP_FLAG_SLOTS = 6  # 연속 3시간 이상 비면 '공백'(렌더러와 같다)
WEEK = "월화수목금토일"
DAY = timedelta(days=1)


def floor_to(x: float, digits: int) -> float:
    f = 10**digits
    return math.floor(x * f + 1e-9) / f


def _ppm(v: float | None) -> str:
    return "" if v is None else f"{v:.1f}"


def _lim(v: float | None) -> str:
    return "" if v is None else (f"{v:.1f}".rstrip("0").rstrip("."))


def _ts(t: datetime | None) -> str:
    return "" if t is None else f"{t:%Y-%m-%d %H:%M}"


def _md(t: datetime) -> str:
    return f"{t:%m/%d}({WEEK[t.weekday()]})"


def range_label(start: datetime, end: datetime) -> str:
    """표 머리에 쓸 기간 이름: 하루면 '11/11(수)', 여러 날이면 '11/05~11/11', 시각이 있으면 '11/11 22:00~11/12 06:00'."""
    midnight = start.time() == datetime.min.time() and end.time() == datetime.min.time()
    if midnight and end - start == DAY:
        return _md(start)
    if midnight:
        return f"{start:%m/%d}~{(end - DAY):%m/%d}"
    return f"{start:%m/%d %H:%M}~{end:%m/%d %H:%M}"


def is_one_day(period: Period) -> bool:
    return period.start.time() == datetime.min.time() and period.end - period.start <= DAY and period.start.date() == (period.end - timedelta(minutes=1)).date()


# ── 굴뚝 하나의 요약(물질을 묶어서) ─────────────────────────────
def _it(row: dict, i: str) -> dict:
    return {k: row.get(f"{i}_{k}") for k in ("max", "mean", "limit", "exceed", "n_near", "n_ok", "n_rows", "max_at", "last_ok", "gap_max", "gap_from", "gap_to", "gap_count")}


def stack_view(row: dict, expected: int, items_in: tuple[str, ...] | list[str] = ITEMS) -> dict:
    """굴뚝 한 줄(행의 숨은 칸 포함) → 상태·최고 기준대비·초과/근접·값 없는 칸·최장 공백. 행이 하나도 없던 물질은 계산에서 뺀다.
    items_in: 볼 물질(리포트에 표시하는 물질. CSV는 7종 전부, 12-09)."""
    its = tuple(items_in)
    items = {i: _it(row, i) for i in its}
    present = [i for i in its if (items[i]["n_rows"] or 0) > 0]
    pct = {i: (100 * items[i]["max"] / items[i]["limit"]) if items[i]["max"] is not None and items[i]["limit"] else None for i in its}
    worst = max(its, key=lambda i: pct[i] if pct[i] is not None else -1)
    exceed = sum(int(items[i]["exceed"] or 0) for i in its)
    near = sum(int(items[i]["n_near"] or 0) for i in its)
    missing = max((expected - int(items[i]["n_ok"] or 0) for i in present), default=None)
    gi = max(its, key=lambda i: items[i]["gap_max"] or 0)
    gap = int(items[gi]["gap_max"] or 0)
    flags = [x for x, on in (("초과", exceed), ("근접", near), ("공백", gap >= GAP_FLAG_SLOTS or not present)) if on]  # 자료 행이 아예 없던 굴뚝도 '공백'(숫자 칸은 빈칸)
    return {
        "items": items, "pct": pct, "worst": worst if pct[worst] is not None else None, "top_pct": pct[worst], "exceed": exceed, "near": near,
        "missing": missing, "rate": None if missing is None or not expected else 100 * (expected - missing) / expected,
        "gap": gap, "gap_from": items[gi]["gap_from"] if gap else None, "gap_to": items[gi]["gap_to"] if gap else None, "gap_count": sum(int(items[i]["gap_count"] or 0) for i in its),
        "flags": flags, "status": {"초과": "기준 초과", "근접": "기준 근접", "공백": "자료 공백"}[flags[0]] if flags else "이상 없음",
    }


# ── CSV ───────────────────────────────────────────────────────
def csv_columns(multi_day: bool) -> list[dict]:
    """열 정의(열 이름·단위·설명). 열 설명 CSV도 이것으로 만든다."""
    day = ([("period_start", "기간 시작", "", "리포트 기간의 시작(YYYY-MM-DD, 시각을 정했으면 YYYY-MM-DD HH:MM)"),
            ("period_end", "기간 끝", "", "리포트 기간의 끝(날짜면 그날까지 포함, 시각이면 그 시각 전까지)")]
           if multi_day else [("day", "기준일", "", "리포트 대상 날짜(YYYY-MM-DD). 여러 날 CSV를 이어 붙여도 구분된다.")])
    base = day + [
        ("site", "사업장", "", "사업장 이름"),
        ("stack", "굴뚝", "", "굴뚝 번호"),
        ("stack_key", "굴뚝 키", "", "내부 식별자(stack_key). 다른 표와 연결할 때 쓴다."),
        ("status", "상태", "", "대표 상태 한 개: 기준 초과 > 기준 근접 > 자료 공백 > 이상 없음(측정값으로 정한 사실이며 AI 판정이 아니다)"),
        ("status_detail", "상태 상세", "", "해당하는 상태를 모두 '·'로 이어 씀(예: 초과·공백)"),
        ("top_pct", "최고 기준대비(%)", "%", "잰 물질 중 높은 쪽의 최고값 ÷ 허용기준. 소수 1자리 내림"),
        ("top_item", "최고 물질", "", "최고 기준대비가 나온 물질"),
        ("exceed_hours", "초과 시간(시간)", "시간", "잰 물질의 초과 칸 합 × 0.5"),
        ("exceed", "초과 칸", "칸", "허용기준 100% 이상인 30분 칸 수(잰 물질 합)"),
        ("near", "근접 칸", "칸", "허용기준 90~100% 칸 수(잰 물질 합)"),
        ("rate", "수신률(%)", "%", "값이 있는 칸 ÷ 기간의 칸 수(물질 중 더 나쁜 쪽). 소수 1자리 내림. 자료 행이 아예 없으면 빈칸"),
        ("missing", "값 없는 칸", "칸", "값이 없는 30분 칸 수(물질 중 더 많은 쪽)"),
        ("gap_hours", "최장 공백(시간)", "시간", "가장 긴 연속 공백(여러 날을 합친 리포트는 날짜마다 나눠 센 공백 중 가장 긴 것)"),
        ("gap_span", "최장 공백 구간", "", "가장 긴 공백의 시작~끝 시각"),
    ]
    per = []
    for i in ALL_ITEMS:  # 12-09: CSV는 측정 물질 7종 전부(그 굴뚝이 재지 않는 물질은 빈칸). 먼지는 mg/Sm³
        n, u = ITEM_LABEL[i], unit_of(i)
        per += [
            (f"{i}_limit", f"{n} 허용기준({u})", u, f"{n} 허용기준(자료에 실린 가장 최근 값)"),
            (f"{i}_max", f"{n} 최고({u})", u, f"{n} 최고값. 값이 없으면 빈칸"),
            (f"{i}_max_at", f"{n} 최고 시각", "", "YYYY-MM-DD HH:MM(같은 값이면 이른 칸)"),
            (f"{i}_pct", f"{n} 기준대비(%)", "%", "최고값 ÷ 허용기준. 소수 1자리 내림"),
            (f"{i}_mean", f"{n} 평균({u})", u, "정상 수신 칸 평균"),
            (f"{i}_exceed", f"{n} 초과 칸", "칸", "100% 이상 칸"),
            (f"{i}_near", f"{n} 근접 칸", "칸", "90~100% 칸"),
            (f"{i}_rate", f"{n} 수신률(%)", "%", "값이 있는 칸 ÷ 기간의 칸 수. 소수 1자리 내림. 자료 행이 아예 없으면 빈칸"),
            (f"{i}_last_ok", f"{n} 마지막 정상 수신", "", "기간 안에서 마지막으로 값이 들어온 칸(YYYY-MM-DD HH:MM)"),
        ]
    return [{"key": k, "label": label, "unit": u, "desc": d} for k, label, u, d in base + per]


GUIDE_NOTE = "초과=허용기준 100% 이상 30분 칸, 근접=90~100%. 값이 없는 칸은 빈칸이며 계산에서 제외. 자료는 최소 약 70분 늦게 도착. 참고용(법적 효력 없음)."


def csv_guide(multi_day: bool) -> list[list[str]]:
    """열 설명 CSV의 행(머리 포함). 데이터 CSV에는 안내 행을 넣지 않는다."""
    return [["열 이름", "단위", "설명"]] + [[c["label"], c["unit"], c["desc"]] for c in csv_columns(multi_day)] + [[], ["※", "", GUIDE_NOTE]]


def _span(a: datetime | None, b: datetime | None, one_day: bool) -> str:
    if a is None or b is None:
        return ""
    if one_day:
        end = "24:00" if b.time() == datetime.min.time() and b.date() > a.date() else f"{b:%H:%M}"
        return f"{a:%H:%M}~{end}"
    return f"{a:%Y-%m-%d %H:%M}~{b:%Y-%m-%d %H:%M}"


def _site_stack(row: dict) -> tuple[str, str]:
    if row.get("site_name"):
        return row["site_name"], str(row.get("stack_code") or "")
    site, _, code = str(row.get("subject", "")).rpartition(" 굴뚝 ")
    return (site or str(row.get("subject", ""))), code


def csv_rows(rows: list[dict], period: Period, expected: int) -> list[list[str]]:
    """굴뚝 행(숨은 칸 포함) → CSV 값(열 순서는 csv_columns와 같다)."""
    one_day = is_one_day(period)
    out = []
    for row in rows:
        v = stack_view(row, expected, ALL_ITEMS)  # CSV는 7종 전부(12-09)
        site, stack = _site_stack(row)
        if one_day:
            head = [f"{period.start:%Y-%m-%d}"]
        else:
            midnight = period.start.time() == datetime.min.time() and period.end.time() == datetime.min.time()
            head = [f"{period.start:%Y-%m-%d}", f"{(period.end - DAY):%Y-%m-%d}"] if midnight else [_ts(period.start), _ts(period.end)]
        r = head + [site, stack, row.get("stack_key", ""), v["status"], "·".join(v["flags"]),
                    "" if v["top_pct"] is None else f"{floor_to(v['top_pct'], 1):.1f}", "" if v["worst"] is None else ITEM_LABEL[v["worst"]],
                    f"{v['exceed'] * 0.5:.1f}", str(v["exceed"]), str(v["near"]),
                    "" if v["rate"] is None else f"{floor_to(v['rate'], 1):.1f}", "" if v["missing"] is None else str(v["missing"]),
                    "" if v["missing"] is None else f"{v['gap'] * 0.5:.1f}", _span(v["gap_from"], v["gap_to"], one_day)]
        for i in ALL_ITEMS:
            it = v["items"][i]
            has = (it["n_rows"] or 0) > 0
            pct = v["pct"][i]
            r += [_lim(it["limit"]), _ppm(it["max"]), _ts(it["max_at"]), "" if pct is None else f"{floor_to(pct, 1):.1f}", _ppm(it["mean"]),
                  str(int(it["exceed"] or 0)) if has else "", str(int(it["n_near"] or 0)) if has else "",
                  f"{floor_to(100 * int(it['n_ok'] or 0) / expected, 1):.1f}" if has and expected else "", _ts(it["last_ok"])]
        out.append(r)
    return out


# ── KPI 합계(이번·직전) ───────────────────────────────────────
def kpi_totals(rows: list[dict], expected: int, n_stacks: int, items: tuple[str, ...] | list[str] = ITEMS) -> dict:
    """모든 굴뚝 행으로 KPI 합계: 초과·근접 굴뚝 수와 칸, 최고 기준대비, 값 없는 칸(행이 없던 굴뚝은 기간 전체를 값 없음으로 센다), 전체 수신률. items: 표시 물질."""
    views = [stack_view(r, expected, items) for r in rows]
    miss = sum(v["missing"] if v["missing"] is not None else expected for v in views)
    slots = expected * n_stacks
    tops = [(v["top_pct"], r.get("subject"), v["worst"], (v["items"][v["worst"]]["max_at"] if v["worst"] else None)) for v, r in zip(views, rows, strict=True) if v["top_pct"] is not None]
    top = max(tops, key=lambda x: (x[0], -(x[3].timestamp() if x[3] else 0))) if tops else (None, None, None, None)
    return {
        "exceed_stacks": sum(1 for v in views if v["exceed"]), "exceed_slots": sum(v["exceed"] for v in views),
        "near_stacks": sum(1 for v in views if v["near"]), "near_slots": sum(v["near"] for v in views),
        "top_pct": top[0], "top_subject": top[1], "top_item": ITEM_LABEL.get(top[2] or "", None), "top_at": top[3],
        "missing": miss, "slots": slots, "rate": None if not slots else 100 * (slots - miss) / slots,
    }


# ── 그래프 자료 ───────────────────────────────────────────────
def granularity(period: Period) -> str:
    """3일(144칸) 이하는 30분 칸, 31일 이하는 날짜별, 그보다 길면 주별."""
    if period.slots <= 144:
        return "slot"
    return "day" if period.end - period.start <= 31 * DAY else "week"


def chart_points(db: Db, keys: list[str], subjects: dict[str, str], period: Period, unit: str, items: tuple[str, ...] | list[str] = ITEMS) -> list[dict]:
    """날짜별·주별 점: 묶음마다 최고 기준대비(%)·초과 칸·정상 칸·있어야 할 칸. 자료가 없는 묶음도 점을 남긴다(값은 None)."""
    if not keys:
        return []
    got = {(r["stack_key"], r["item"], r["b"]): r for r in db.query(
        f"""
        SELECT stack_key, item, date_trunc(%s, measured_at) AS b,
               max(ratio_pct) FILTER (WHERE status_code = 0 AND value IS NOT NULL) AS max_pct,
               count(*) FILTER (WHERE status_code = 0 AND ratio_pct {EXCEED_SQL}) AS ex,
               count(*) FILTER (WHERE status_code = 0 AND value IS NOT NULL) AS ok
        FROM obs.measurement_30m
        WHERE stack_key = ANY(%s) AND item = ANY(%s) AND measured_at >= %s AND measured_at < %s
        GROUP BY 1, 2, 3
        """,
        [unit, keys, list(items), period.start, period.end],
    )}
    step = DAY if unit == "day" else 7 * DAY
    b = datetime.combine(period.start.date(), datetime.min.time())
    if unit == "week":
        b -= timedelta(days=b.weekday())  # date_trunc('week')는 월요일
    buckets = []
    while b < period.end:
        lo, hi = max(b, period.start), min(b + step, period.end)
        buckets.append((b, int((hi - lo) / SLOT)))
        b += step
    out = []
    for k in keys:
        per_item = {}
        for i in items:
            pts = []
            for bt, exp in buckets:
                r = got.get((k, i, bt))
                pts.append({"t": bt, "max_pct": None if r is None or r["max_pct"] is None else round(float(r["max_pct"]), 1),
                            "exceed": 0 if r is None else int(r["ex"]), "ok": 0 if r is None else int(r["ok"]), "expected": exp})
            per_item[i] = pts
        out.append({"stack_key": k, "subject": subjects.get(k, k), "items": per_item})
    return out
