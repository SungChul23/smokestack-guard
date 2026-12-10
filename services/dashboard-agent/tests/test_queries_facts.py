"""사실 조회(app/tools/queries_facts.py, 12-10): 발생·끊김·굴뚝 단계·확인 요망·사업장 목록. 자료는 conftest의 합성 관측."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.tools.plan_call import Ctx, run_tool
from app.tools.queries_facts import _pct
from app.tools.render import render
from tests.conftest import NOW, stack_key

ALL = {"scope": "national"}


def call(db, tool, **a):
    return run_tool(tool, {**ALL, **a}, Ctx(db, NOW, []))


def test_a_run_of_slots_counts_once(pgdb):
    r = call(pgdb, "events", items=["nox"], period="yesterday")  # 가나에너지 1번: 12:30 120%, 13:00 110%가 이어진다
    assert [(x["place"], x["n_times"], x["n_slots"], x["longest"], x["peak"]) for x in r.rows] == [("가나에너지(주) 굴뚝 1", 1, 2, 2, 120.0)]
    assert "모두 1번(2칸)" in render(r)


def test_any_stage_can_be_counted_not_only_exceed(pgdb):
    r = call(pgdb, "events", items=["nox"], period="yesterday", grade="위험")  # 가나에너지 2번은 하루 내내 92%
    assert [(x["place"], x["n_times"], x["n_slots"]) for x in r.rows] == [("가나에너지(주) 굴뚝 2", 1, 48)]
    r = call(pgdb, "events", items=["nox"], period="yesterday", grade="경고")
    assert r.status == "empty" and "없습니다" in render(r)


def test_breaks_are_value_then_blank_and_silent_stacks_are_told(pgdb):
    r = call(pgdb, "missing", items=["nox"], period="yesterday", order="times")  # 가나에너지 1번: 점검 3칸 + 줄 없음 2칸
    assert [(x["place"], x["n_times"], x["n_slots"], x["longest"], x["why"]) for x in r.rows] == [("가나에너지(주) 굴뚝 1", 2, 5, 3, "점검중 3칸")]
    assert r.summary["n_silent_stacks"] == 1  # 다라화학은 하루 종일 미수신이라 끊긴 횟수가 0이다
    r = call(pgdb, "missing", items=["nox"], period="yesterday", order="total")
    assert (r.rows[0]["place"], r.rows[0]["n_slots"], r.rows[0]["rate"]) == ("다라화학㈜ 굴뚝 1", 48, 100.0)


def test_a_reason_counts_only_that_status(pgdb):
    r = call(pgdb, "missing", items=["nox"], period="yesterday", empty_reason="inspection")
    assert [(x["place"], x["n_times"], x["n_slots"]) for x in r.rows] == [("가나에너지(주) 굴뚝 1", 1, 3)]


def test_normal_stacks_are_only_normal_ones(pgdb):
    r = call(pgdb, "stages")
    assert {k: r.summary[f"n_{k}"] for k in ("초과", "위험", "정상", "값 없음")} == {"초과": 0, "위험": 1, "정상": 3, "값 없음": 1}
    r = call(pgdb, "stages", grade="정상")
    assert {x["place"] for x in r.rows} == {"가나에너지(주) 굴뚝 1", "다라화학㈜ 굴뚝 1", "마바제철 주식회사 굴뚝 1"}
    assert "굴뚝 5곳 중 정상인 곳은 3곳" in render(r)


def test_a_missing_item_takes_the_stack_out_of_normal(pgdb):
    key = [stack_key("S3", "1"), "sox", datetime(2026, 11, 12, 11, 30)]
    pgdb.conn.execute("UPDATE obs.measurement_30m SET value = NULL, ratio_pct = NULL, status_code = 3 WHERE stack_key = %s AND item = %s AND measured_at = %s", key)
    try:
        r = call(pgdb, "stages", grade="일부 확인 불가")
        assert [(x["place"], x["unknown"]) for x in r.rows] == [("마바제철 주식회사 굴뚝 1", "SOx")]
        assert call(pgdb, "stages").summary["n_정상"] == 2
    finally:
        pgdb.conn.execute("UPDATE obs.measurement_30m SET value = 1.0, ratio_pct = 1.0, status_code = 0 WHERE stack_key = %s AND item = %s AND measured_at = %s", key)


def test_never_over_a_percent_lists_the_rest_too(pgdb):
    r = call(pgdb, "stages", items=["nox"], period="yesterday", below=100)
    assert {x["place"] for x in r.rows} == {"가나에너지(주) 굴뚝 2", "마바제철 주식회사 굴뚝 1"}
    assert "100% 이상이 있던 곳 1곳" in render(r)


def test_two_times_are_compared_on_stacks_known_both_times(pgdb):
    r = call(pgdb, "stages", period_b="yesterday_same_time")  # 어제 11:30은 다라화학 미수신
    assert (r.summary["n_both"], r.summary["warn_before"], r.summary["warn_now"]) == (3, 1, 1)
    assert "같습니다" in render(r)


def test_needs_check_is_measured_risk_plus_ai_entry(pgdb):
    at = datetime(2026, 11, 12, 11, 30)
    c = pgdb.conn
    c.execute("INSERT INTO ml.run (run_id, as_of, started_at, finished_at, rules_version, result) VALUES ('facts', %s, now(), now(), 'v2', 'ok')", [at])
    try:
        for sid, code, rule, stage in (("S2", "1", "model_entry", "경고"), ("S3", "1", "normal", "정상")):
            c.execute("INSERT INTO ml.decision (measured_at, stack_key, item, stage, rule, rules_version, ratio_pct, entry_prob_60m, run_id, written_at) VALUES (%s,%s,'nox',%s,%s,'v2',60,0.7,'facts',now())",
                      [at, stack_key(sid, code), stage, rule])
        r = call(pgdb, "needs_check")
        assert [(x["place"], x["why"]) for x in r.rows] == [("가나에너지(주) 굴뚝 2", "실측 위험"), ("다라화학㈜ 굴뚝 1", "AI 사전 예측")]
        assert "2곳입니다: 실측 위험 이상 1곳, AI 사전 예측만 있는 곳 1곳" in render(r)
    finally:
        c.execute("DELETE FROM ml.decision WHERE run_id = 'facts'")
        c.execute("DELETE FROM ml.run WHERE run_id = 'facts'")


def test_place_list_comes_from_reference_not_measurements(pgdb):
    r = call(pgdb, "place_list", scope="region", region="경기")
    assert {(x["place"], x["n_stacks"]) for x in r.rows} == {("가나에너지(주)", 2), ("사아정유", 1)}  # 관측이 없는 사아정유도 나온다
    assert [x["place"] for x in call(pgdb, "place_list", min_stacks=2).rows] == ["가나에너지(주)"]


def test_one_time_is_one_slot_and_last_hours_ends_at_the_latest_slot(pgdb):
    q = {"items": ["nox"], "metric": "ratio", "agg": "max", "by": "stack"}
    r = call(pgdb, "compose", **q, period="yesterday", at_time="13:00")
    assert r.meta.start == datetime(2026, 11, 11, 13) and r.meta.end == datetime(2026, 11, 11, 13, 30) and r.rows[0]["v"] == 110
    r = call(pgdb, "compose", **q, last_hours=3)
    assert (r.meta.start, r.meta.end) == (datetime(2026, 11, 12, 9), datetime(2026, 11, 12, 12))


def test_a_trend_shows_the_peak_hidden_by_the_average(pgdb):
    r = call(pgdb, "compose", scope="stack_named", name="가나에너지(주) 굴뚝 1", items=["nox"], metric="ratio", agg="mean", by="time", period="yesterday", peaks=True)
    at12 = next(x for x in r.rows if x["g0"] == datetime(2026, 11, 11, 12))
    assert (at12["v"], at12["top"], at12["n_over"]) == (80.0, 120.0, 1) and (at12["grade"], at12["top_grade"]) == ("경고", "초과")


@pytest.mark.parametrize(("v", "want"), [(69.96, 69.9), (70.0, 70.0), (99.97, 99.9), (120.04, 120.0), (None, None)])
def test_rounding_never_crosses_a_stage(v, want):
    assert _pct(v) == want
