"""리포트 내려받기·인쇄 자료(결정 2026-12-01): CSV 33열·열 설명, 최장 공백, KPI 합계, 직전 기간 열 이름, 날짜별·주별 그래프 자료.
기대값은 tests/conftest.py의 합성 자료로 직접 계산했다(가나에너지 1번 NOx: 11-11 하루 정상 43칸, 12:30 60·13:00 55 초과, 02:30~04:00 점검 3칸, 04:30~05:30 행 없음 2칸)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.tools.core import ToolResult
from app.tools.plan_call import Ctx, run_plan
from app.tools.report_pdfdata import csv_columns, csv_guide, floor_to, range_label
from tests.conftest import NOW

SNAPSHOT_SQL = Path(__file__).resolve().parents[3] / "specs" / "d-analytics" / "322-agent-reports" / "contracts" / "report_snapshot.sql"


def run(db, args) -> ToolResult:
    return run_plan({"card": "report", "args": args}, Ctx(db, NOW, []))


def _csv(r: ToolResult) -> dict[str, dict[str, str]]:
    labels = [c["label"] for c in r.summary["csv_columns"]]
    return {row[labels.index("굴뚝 키")]: dict(zip(labels, row, strict=True)) for row in r.summary["csv_rows"]}


def test_csv_has_78_columns_for_one_day_and_79_with_a_period():  # 12-09: 공통 15 + 물질 7종 × 9(예전 2종일 때 33)
    one, many = csv_columns(False), csv_columns(True)
    assert len(one) == 78 and len(many) == 79
    assert [c["label"] for c in one[:5]] == ["기준일", "사업장", "굴뚝", "굴뚝 키", "상태"] and [c["label"] for c in many[:2]] == ["기간 시작", "기간 끝"]
    labels = [c["label"] for c in one]
    for n in ("NOx", "SOx"):  # 개선안 29열 + 물질별 수신률·마지막 정상 수신
        assert {f"{n} 허용기준(ppm)", f"{n} 최고 시각", f"{n} 근접 칸", f"{n} 수신률(%)", f"{n} 마지막 정상 수신"} <= set(labels)
    guide = csv_guide(False)
    assert guide[0] == ["열 이름", "단위", "설명"] and len(guide) == 1 + 78 + 2 and guide[-1][0] == "※"


def test_floor_never_rounds_up_to_the_limit():
    assert floor_to(99.96, 1) == 99.9 and floor_to(89.583, 1) == 89.5 and floor_to(120.0, 1) == 120.0


def test_csv_rows_for_a_day(pgdb):
    r = run(pgdb, {"scope": "national", "kind": "date", "date": "2026-11-11"})
    rows = _csv(r)
    a = rows["S1지역|S1사업장|1"]
    assert (a["기준일"], a["사업장"], a["굴뚝"], a["상태"], a["상태 상세"]) == ("2026-11-11", "가나에너지(주)", "1", "기준 초과", "초과")
    assert (a["최고 기준대비(%)"], a["최고 물질"], a["초과 시간(시간)"], a["초과 칸"], a["근접 칸"]) == ("120.0", "NOx", "1.0", "2", "0")
    assert (a["수신률(%)"], a["값 없는 칸"], a["최장 공백(시간)"], a["최장 공백 구간"]) == ("89.5", "5", "1.5", "02:30~04:00")  # 43/48 = 89.58 → 내림 89.5
    assert (a["NOx 허용기준(ppm)"], a["NOx 최고(ppm)"], a["NOx 최고 시각"], a["NOx 기준대비(%)"], a["NOx 평균(ppm)"]) == ("50", "60.0", "2026-11-11 12:30", "120.0", "21.7")
    assert (a["NOx 수신률(%)"], a["NOx 마지막 정상 수신"], a["SOx 수신률(%)"], a["SOx 최고 시각"]) == ("89.5", "2026-11-11 23:30", "100.0", "2026-11-11 00:00")
    near = rows["S1지역|S1사업장|2"]
    assert (near["상태"], near["근접 칸"], near["NOx 근접 칸"]) == ("기준 근접", "48", "48")  # 하루 종일 92%
    down = rows["S2지역|S2사업장|1"]  # 하루 종일 미수신(상태 행만 있다)
    assert (down["상태"], down["수신률(%)"], down["값 없는 칸"], down["최장 공백(시간)"], down["최장 공백 구간"], down["NOx 최고(ppm)"]) == ("자료 공백", "0.0", "48", "24.0", "00:00~24:00", "")
    none = rows["S4지역|S4사업장|1"]  # 자료 행이 아예 없다: 0이 아니라 빈칸, 상태는 자료 공백
    assert (none["상태"], none["수신률(%)"], none["값 없는 칸"], none["최장 공백(시간)"], none["NOx 초과 칸"], none["NOx 수신률(%)"]) == ("자료 공백", "", "", "", "", "")


def test_csv_for_a_period_has_start_and_end_columns(pgdb):
    r = run(pgdb, {"scope": "national", "kind": "range", "date_from": "2026-11-10", "date_to": "2026-11-11"})
    labels = [c["label"] for c in r.summary["csv_columns"]]
    row = dict(zip(labels, r.summary["csv_rows"][0], strict=True))
    assert len(labels) == 79 and (row["기간 시작"], row["기간 끝"]) == ("2026-11-10", "2026-11-11")
    night = run(pgdb, {"scope": "stack_named", "name": "가나에너지 1번", "kind": "range", "date_from": "2026-11-11", "date_to": "2026-11-12", "time_from": "22:00", "time_to": "06:00"})
    nrow = dict(zip([c["label"] for c in night.summary["csv_columns"]], night.summary["csv_rows"][0], strict=True))
    assert (nrow["기간 시작"], nrow["기간 끝"], nrow["수신률(%)"]) == ("2026-11-11 22:00", "2026-11-12 06:00", "100.0")


def test_longest_gap_per_stack_and_item(pgdb):
    row = run(pgdb, {"scope": "stack_named", "name": "가나에너지 1번", "kind": "date", "date": "2026-11-11"}).rows[0]
    assert (row["nox_gap_max"], row["nox_gap_from"], row["nox_gap_to"], row["nox_gap_count"]) == (3, datetime(2026, 11, 11, 2, 30), datetime(2026, 11, 11, 4, 0), 2)
    assert (row["sox_gap_max"], row["sox_gap_count"]) == (0, 0)


def test_kpi_totals_now_and_prior_and_column_names(pgdb):
    sec = run(pgdb, {"scope": "national", "kind": "date", "date": "2026-11-11"}).summary["sections"]
    now, prev = sec["kpi"]["now"], sec["kpi"]["prev"]
    assert (now["exceed_stacks"], now["exceed_slots"], now["near_stacks"], now["near_slots"]) == (1, 2, 1, 48)
    assert (now["top_pct"], now["top_subject"], now["top_item"], now["top_at"]) == (120.0, "가나에너지(주) 굴뚝 1", "NOx", datetime(2026, 11, 11, 12, 30))
    assert (now["missing"], now["slots"], floor_to(now["rate"], 1)) == (101, 240, 57.9)  # 자료 행이 없던 굴뚝은 하루 전체를 값 없음으로 센다
    assert (prev["exceed_stacks"], prev["top_pct"], prev["missing"], prev["rate"]) == (1, 300.0, 48, 80.0)  # 11-10: 마바제철 150(기준의 300%)
    assert sec["change"]["cols"] == ["11/11(수)", "11/10(화)"]


def test_range_labels():
    assert range_label(datetime(2026, 11, 5), datetime(2026, 11, 12)) == "11/05~11/11"
    assert range_label(datetime(2026, 11, 11, 22), datetime(2026, 11, 12, 6)) == "11/11 22:00~11/12 06:00"


def test_chart_granularity_slot_day_week(pgdb):
    day = run(pgdb, {"scope": "national", "kind": "date", "date": "2026-11-11"}).summary
    assert day["chart"] == {"granularity": "slot"} and len(day["series"]) == 3  # 값이 있는 굴뚝만 그래프(12-09: 값 없는 2곳은 빈 그래프였다)
    week = run(pgdb, {"scope": "national", "kind": "weekly"}).summary  # 지난 7일: 날짜별 점
    assert week["chart"]["granularity"] == "day" and week["series_omitted"]
    s1 = next(s for s in week["chart"]["stacks"] if s["stack_key"] == "S1지역|S1사업장|1")
    pts = {p["t"]: p for p in s1["items"]["nox"]}
    assert len(pts) == 7 and pts[datetime(2026, 11, 11)] == {"t": datetime(2026, 11, 11), "max_pct": 120.0, "exceed": 2, "ok": 43, "expected": 48}
    assert pts[datetime(2026, 11, 5)]["max_pct"] is None and pts[datetime(2026, 11, 5)]["ok"] == 0
    long = run(pgdb, {"scope": "national", "kind": "range", "date_from": "2026-09-01", "date_to": "2026-11-11"}).summary  # 72일: 주별 점
    assert long["chart"]["granularity"] == "week"
    w = next(s for s in long["chart"]["stacks"] if s["stack_key"] == "S1지역|S1사업장|1")["items"]["nox"]
    bucket = next(p for p in w if p["t"] == datetime(2026, 11, 9))  # 월요일에 시작하는 주
    assert (bucket["exceed"], bucket["ok"], bucket["expected"]) == (2, 48 + 43, 3 * 48)  # 11-09(행 없음)·11-10·11-11, 끝은 기간 끝에서 자른다


def test_daily_endpoint_serves_the_full_csv(pgdb, monkeypatch):
    from fastapi.testclient import TestClient

    from app.db import get_conn
    from app.main import app

    pgdb.conn.execute(SNAPSHOT_SQL.read_text(encoding="utf-8"))
    try:
        run(pgdb, {"scope": "national", "kind": "date", "date": "2026-11-11"})  # 만들어 저장한다
        monkeypatch.setenv("AUTH_DISABLED", "1")
        app.dependency_overrides[get_conn] = lambda: pgdb.conn
        try:
            body = TestClient(app).get("/agent/report/daily", params={"day": "2026-11-11"}).json()
        finally:
            app.dependency_overrides.clear()
        assert len(body["csv_columns"]) == 78 and len(body["csv_rows"]) == 5 and body["csv_guide"][0] == ["열 이름", "단위", "설명"]
    finally:
        pgdb.conn.execute("DROP TABLE IF EXISTS app.report_snapshot")
