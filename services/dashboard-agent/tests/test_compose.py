"""조립 조회(app/tools/compose.py, 12-09): 칸 → SQL 하나. 시험 자료(conftest)로 숫자를 직접 맞춘다.

11-11: 가나에너지 굴뚝 1 NOx 12:30 120%·13:00 110%(초과 2칸), 02:30~03:30 점검 3칸, 04:30·05:00 행 없음 2칸, 그 밖 40%.
가나에너지 굴뚝 2 NOx 92%. 다라화학 그날 하루 종일 미수신(상태 3). 마바제철 20%. 마지막 칸 11-12 11:30.
"""

from __future__ import annotations

from app.tools.render import render
from tests.test_decisions import call

DAY = {"date_from": "2026-11-11", "date_to": "2026-11-11"}


def data(pgdb, **args):
    return call(pgdb, "compose", {"scope": "national", **args})


def test_latest_by_sido(pgdb):
    r = data(pgdb, items=["nox"], metric="ratio", agg="latest", by="sido", period="latest")
    got = {x["g0"]: (x["v"], x["who"]) for x in r.rows}
    assert got["경기도"] == (92.0, "가나에너지(주) 굴뚝 2") and got["충청북도"][0] == 60.0 and got["울산광역시"][0] == 20.0
    assert [x["g0"] for x in r.rows][0] == "경기도" and r.rows[0]["grade"] == "위험"


def test_exceed_slots_and_longest_by_site(pgdb):
    r = data(pgdb, items=["nox"], metric="exceed", agg="count", by="site", **DAY)
    assert {x["g0"]: x["v"] for x in r.rows}["가나에너지(주)"] == 2
    r = data(pgdb, items=["nox"], metric="exceed", agg="longest", by="site", **DAY)
    assert r.rows[0]["g0"] == "가나에너지(주)" and r.rows[0]["v"] == 2 and r.rows[0]["who"] == "가나에너지(주) 굴뚝 1"


def test_empty_counts_missing_rows_and_status_rows_not_zero(pgdb):
    r = data(pgdb, items=["nox"], metric="empty", agg="count", by="site", **DAY)
    got = {x["g0"]: x["v"] for x in r.rows}
    assert got["다라화학㈜"] == 48 and got["가나에너지(주)"] == 5  # 점검 3 + 행 없음 2
    r = data(pgdb, items=["nox"], metric="empty", agg="longest", by="site", **DAY)
    assert {x["g0"]: x["v"] for x in r.rows}["다라화학㈜"] == 48
    r = data(pgdb, items=["nox"], metric="empty", agg="rate", by="site", **DAY)
    assert {x["g0"]: x["v"] for x in r.rows}["다라화학㈜"] == 100.0


def test_two_pollutants_side_by_side_not_added(pgdb):
    r = call(pgdb, "compose", {"scope": "stack_named", "name": "가나에너지(주) 굴뚝 2", "items": ["nox", "sox"], "metric": "ratio", "agg": "latest", "period": "latest"})
    assert {x["g0"]: x["v"] for x in r.rows} == {"NOx": 92.0, "SOx": 5.0}


def test_region_trend_by_site_and_grade_counts(pgdb):
    r = call(pgdb, "compose", {"scope": "region", "region": "경기", "items": ["nox"], "metric": "ratio", "agg": "series", "by": "site", "period": "today"})
    assert r.status == "ok" and {x["g1"] for x in r.rows} == {"가나에너지(주)"} and r.columns[0]["label"].startswith("추이(")
    r = data(pgdb, items=["nox"], metric="grade", agg="count", by="sido", period="latest")
    gg = {x["g0"]: x for x in r.rows}
    assert gg["경기도"]["n_위험"] == 1 and gg["경기도"]["n_정상"] == 1 and gg["충청북도"]["n_정상"] == 1


def test_change_between_and_unknown_item_is_empty_not_error(pgdb):
    r = data(pgdb, items=["nox"], metric="change", agg="between", by="stack", **DAY)
    assert {x["g0"]: x["v"] for x in r.rows}["가나에너지(주) 굴뚝 1"] == 0.0
    r = data(pgdb, items=["tsp"], metric="ratio", agg="max", period="today")
    assert r.status == "empty"


def test_render_writes_something_for_every_shape(pgdb):
    for args in ({"items": ["nox"], "metric": "ratio", "agg": "latest", "by": "sido", "period": "latest"},
                 {"items": ["nox"], "metric": "exceed", "agg": "count", "by": "site", **DAY},
                 {"items": ["nox"], "metric": "grade", "agg": "count", "by": "sido", "period": "latest"},
                 {"items": ["nox"], "metric": "grade", "agg": "latest", "grade": "위험", "or_above": True, "period": "latest"}):
        text = render(data(pgdb, **args))
        assert len(text.splitlines()) >= 2, (args, text)  # 제목 + 한 줄 이상
    assert "가장 높은 곳은 경기도(기준 대비 지금 92.0%, 가나에너지(주) 굴뚝 2)" in render(data(pgdb, items=["nox"], metric="ratio", agg="latest", by="sido", period="latest"))


def test_at_least_filters_on_the_aggregated_value(pgdb):
    r = data(pgdb, items=["nox"], metric="ratio", agg="latest", by="stack", period="latest", at_least=50)
    assert {x["g0"] for x in r.rows} == {"가나에너지(주) 굴뚝 2", "다라화학㈜ 굴뚝 1"}  # 92%·60%만(40%·20% 제외)


def test_days_with_an_exceedance(pgdb):
    r = data(pgdb, items=["nox"], metric="exceed", agg="count", by="day", date_from="2026-11-10", date_to="2026-11-12")
    assert {x["g0"]: x["v"] for x in r.rows} == {"2026-11-11": 2, "2026-11-10": 1}  # 초과한 날 이틀(11-10 마바제철 300%), 초과 0인 11-12는 빠진다


def test_limit_scale_is_a_what_if_on_the_same_data(pgdb):
    now = data(pgdb, items=["nox"], metric="grade", agg="latest", grade="위험", or_above=True, period="latest")
    lower = data(pgdb, items=["nox"], metric="grade", agg="latest", grade="위험", or_above=True, period="latest", limit_scale=0.6)
    assert now.summary["n_matched"] == 1 and lower.summary["n_matched"] == 2  # 기준을 0.6배로 낮추면 60%였던 다라화학도 100%로 위험 이상
    assert any("가정한 계산" in n for n in data(pgdb, items=["nox"], metric="ratio", agg="latest", by="stack", period="latest", limit_scale=0.9).notices)


def test_two_moments_side_by_side(pgdb):
    from app.tools.plan_call import Ctx, run_tool
    from tests.conftest import NOW

    r = run_tool("compose", {"scope": "national", "items": ["nox"], "metric": "grade", "agg": "latest", "grade": "주의", "or_above": True,
                             "period": "latest", "period_b": "yesterday_same_time"}, Ctx(pgdb, NOW, []))
    c = r.summary["compare"]
    assert c["n_matched_a"] == 1 and c["n_matched_b"] is not None and "하루 전 같은 시각" in c["label_b"]
    assert "이번에는 1곳" in render(r)
