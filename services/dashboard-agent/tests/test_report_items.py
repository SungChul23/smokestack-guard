"""리포트 물질 7종(12-09 결정): 7종을 계산하고 표·그래프·합계는 2종만. 표에 없는 물질은 요약 재료(other_items)·기본 요약 줄로, CSV는 7종 전부.

시험 DB에 운영처럼 HCl·먼지(tsp) 행을 잠깐 넣는다(운영 obs.measurement_30m의 물질 제약은 12-09에 7종으로 넓혀졌다).
가나에너지 굴뚝 1: HCl(기준 15 ppm) 11-11 12:30·13:00 18 ppm(120%, 초과 2칸), 그 밖 3 ppm. 굴뚝 2: 먼지(기준 20 mg/Sm³) 10 mg/Sm³(50%).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.tools.plan_call import PlanError, report_pollutants
from app.tools.report import other_items_line
from tests.conftest import AS_OF, FIRST, stack_key
from tests.test_decisions import call

SEVEN = "('nox', 'sox', 'tsp', 'hcl', 'co', 'nh3', 'hf')"
REPORT = {"scope": "site_named", "name": "가나에너지", "kind": "date", "date": "2026-11-11"}


@pytest.fixture()
def seven(pgdb):
    c = pgdb.conn
    c.execute("ALTER TABLE obs.measurement_30m DROP CONSTRAINT IF EXISTS measurement_30m_item_check")
    c.execute(f"ALTER TABLE obs.measurement_30m ADD CONSTRAINT measurement_30m_item_check CHECK (item IN {SEVEN})")
    rows, t = [], FIRST
    while t <= AS_OF:
        hcl = 18.0 if t.strftime("%Y-%m-%d %H:%M") in ("2026-11-11 12:30", "2026-11-11 13:00") else 3.0
        rows.append((stack_key("S1", "1"), "hcl", t, hcl, 15.0, hcl / 15.0 * 100))
        rows.append((stack_key("S1", "2"), "tsp", t, 10.0, 20.0, 50.0))
        t += timedelta(minutes=30)
    with c.cursor() as cur:
        cur.executemany("INSERT INTO obs.measurement_30m (stack_key, item, measured_at, value, limit_value, ratio_pct, status_code, load_path, loaded_at)"
                        " VALUES (%s,%s,%s,%s,%s,%s,0,'recent',now())", rows)
    yield
    c.execute("DELETE FROM obs.measurement_30m WHERE item NOT IN ('nox', 'sox')")


def test_more_than_two_measured_shows_nox_sox_and_keeps_the_rest_for_the_summary(pgdb, seven):
    r = call(pgdb, "report", REPORT)
    s = r.summary
    assert [x["id"] for x in s["items"]] == ["nox", "sox"] and s["items_measured"] == ["nox", "sox", "tsp", "hcl"]
    assert s["items_choice"] == {"options": ["nox", "sox", "tsp", "hcl"], "shown": ["nox", "sox"]}
    assert any("물질 4종" in n and "두 물질을 골라" in n for n in r.notices)
    other = s["sections"]["other_items"]
    assert set(other) == {"tsp", "hcl"} and other["hcl"]["exceed_slots"] == 2 and other["hcl"]["exceed_top"][0]["subject"] == "가나에너지(주) 굴뚝 1"
    assert other["tsp"]["unit"] == "mg/Sm³" and other["tsp"]["exceed_slots"] == 0 and other["tsp"]["n_stacks"] == 1
    assert other_items_line(other) == "표에 넣지 않은 물질: HCl 초과 2칸(굴뚝 1곳, 가장 많은 곳 가나에너지(주) 굴뚝 1), 먼지(TSP)은(는) 초과·근접 없음."
    labels = [c["label"] for c in s["csv_columns"]]
    assert "먼지(TSP) 최고(mg/Sm³)" in labels and "HCl 최고(ppm)" in labels and len(labels) == 78  # CSV는 7종 전부
    row1 = next(x for x in s["csv_rows"] if x[3] == stack_key("S1", "1"))
    assert row1[labels.index("HCl 초과 칸")] == "2" and row1[labels.index("먼지(TSP) 최고(mg/Sm³)")] == ""  # 재지 않는 물질은 빈칸


def test_chosen_two_items_drive_the_table_order_and_units(pgdb, seven):
    r = call(pgdb, "report", {**REPORT, "pollutants": ["hcl", "dust"]})
    s = r.summary
    assert [x["id"] for x in s["items"]] == ["hcl", "tsp"] and "items_choice" not in s
    assert [c["label"] for c in r.columns][:4] == ["굴뚝(사업장·번호)", "HCl 최고값", "HCl 평균", "HCl 허용기준"]
    assert next(c for c in r.columns if c["key"] == "tsp_max")["unit"] == "mg/Sm³"
    assert r.rows[0]["subject"] == "가나에너지(주) 굴뚝 1"  # HCl 초과 2칸이 먼저
    assert set(s["sections"]["other_items"]) == {"nox", "sox"} and s["sections"]["exceed"]["hcl"]["slots"] == 2


def test_text_names_the_chosen_items_and_the_rest_line(pgdb, seven):
    from app.tools.render import render

    text = render(call(pgdb, "report", {**REPORT, "pollutants": ["hcl", "dust"]}))
    assert "HCl" in text and "NOx" not in text.split("표에 넣지 않은 물질")[0], text


def test_two_or_fewer_measured_needs_no_choice(pgdb):
    r = call(pgdb, "report", REPORT)
    assert [x["id"] for x in r.summary["items"]] == ["nox", "sox"] and "items_choice" not in r.summary and r.summary["sections"]["other_items"] == {}


def test_report_pollutant_words():
    assert report_pollutants("hcl·dust") == ["hcl", "tsp"] and report_pollutants(None) is None
    with pytest.raises(PlanError):
        report_pollutants(["nox", "sox", "hcl"])
