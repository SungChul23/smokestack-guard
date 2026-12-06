"""빈 칸 현황(12-06): 한 조회로 빈 칸 수·이유(상태 코드)·끝까지 이어진 빈 구간 시작·마지막 정상.
시험 자료(conftest, 2026-11-11 하루): 가나에너지 1 = 점검 3칸 + 줄 없음 2칸, 다라화학 1 = 하루 종일 미수신 48칸, 사아정유 1 = 자료 없음."""

from datetime import datetime

import pytest

from app.tools.core import PsycopgDb, Scope, latest_as_of, resolve_period
from app.tools.queries_empty import empty_cells
from tests.conftest import NOW, stack_key

DAY = "2026-11-11"


def _run(pgdb, scope=None, focus="empty", day=DAY, period="date"):
    db = PsycopgDb(pgdb.conn)
    as_of = latest_as_of(db, NOW)
    p = resolve_period(period, NOW, as_of, day)
    return empty_cells(db, scope or Scope("national", "전국"), "nox", p, focus, as_of)


def _row(res, site, code):
    return next(x for x in res.rows if x["stack_key"] == stack_key(site, code))


def test_counts_each_reason_and_rows_that_never_came(pgdb):
    res = _run(pgdb)
    assert res.summary["expected_slots"] == 48 and res.summary["n_stacks"] == 5 and res.summary["n_with_empty"] == 3
    s1 = _row(res, "S1", "1")
    assert (s1["n_empty"], s1["n_inspection"], s1["n_no_row"], s1["n_check"]) == (5, 3, 2, 3)
    s2 = _row(res, "S2", "1")
    assert (s2["n_empty"], s2["n_no_signal"], s2["empty_pct"]) == (48, 48, 100.0)
    s4 = _row(res, "S4", "1")
    assert (s4["n_empty"], s4["n_no_row"], s4["last_ok"]) == (48, 48, None)
    assert [x["stack_key"] for x in res.rows][-1] == stack_key("S1", "1")  # 빈 칸 많은 순(48·48·5)
    assert all(x["n_empty"] > 0 for x in res.rows)  # 빈 칸 없는 굴뚝은 목록에 없다


def test_the_empty_run_to_the_end_starts_after_the_last_good_value(pgdb):
    res = _run(pgdb)
    s2 = _row(res, "S2", "1")
    assert s2["empty_since"] == datetime(2026, 11, 11, 0, 0) and s2["empty_reason"] == "미수신"  # 마지막 정상 11-10 23:30 다음 칸
    assert s2["last_ok"] == datetime(2026, 11, 10, 23, 30)
    s1 = _row(res, "S1", "1")
    assert s1["empty_since"] is None and s1["empty_reason"] == ""  # 하루 끝은 정상 값: 끝까지 이어진 빈 구간 없음
    assert _row(res, "S4", "1")["empty_reason"] == "줄 없음"


def test_a_named_reason_only_changes_the_order(pgdb):
    res = _run(pgdb, focus="inspection")
    assert [x["stack_key"] for x in res.rows] == [stack_key("S1", "1")] and "점검중 많은 순" in res.title
    none = _run(pgdb, focus="stopped")
    assert none.rows == [] and none.notices == ["이 기간에 가동중지이 있는 굴뚝이 없습니다."]


def test_one_stack_adds_the_runs_with_reasons(pgdb):
    db = PsycopgDb(pgdb.conn)
    res = _run(pgdb, scope=Scope("stack", "가나에너지(주) 굴뚝 1", stack_key=stack_key("S1", "1")))
    runs = res.summary["runs"]
    assert [(r["minutes"], r["reason"]) for r in runs] == [(90, "점검중"), (60, "수신 기록 없음")]


def test_matches_the_pieces_the_old_tools_returned(pgdb):
    """같은 사실: 수신률 도구의 정상 칸 = 기대 칸 - 빈 칸, 빈 구간 도구의 이유별 합 = 이유별 칸."""
    from app.tools.queries import gap_runs, reception

    db = PsycopgDb(pgdb.conn)
    as_of = latest_as_of(db, NOW)
    p = resolve_period("date", NOW, as_of, DAY)
    nat = Scope("national", "전국")
    new = {x["stack_key"]: x for x in empty_cells(db, nat, "nox", p, "empty", as_of).rows}
    old = {x["stack_key"]: x for x in reception(db, nat, "nox", p, "rate", as_of).rows}
    for k, x in new.items():
        assert old[k]["n_ok"] == x["n_slots"] - x["n_empty"]
    g = gap_runs(db, Scope("stack", "", stack_key=stack_key("S1", "1")), "nox", p, as_of).summary["by_reason"]
    s1 = new[stack_key("S1", "1")]
    assert g == {"점검중": s1["n_inspection"], "수신 기록 없음": s1["n_no_row"]}


def test_slots_that_have_not_arrived_yet_are_not_empty(pgdb):
    """오늘(최신 칸 11:30까지): 아직 오지 않은 칸을 빈 칸으로 세지 않는다."""
    res = _run(pgdb, period="today", day=None)
    assert res.summary["expected_slots"] == 24  # 00:00 ~ 11:30 칸
    assert _row(res, "S4", "1")["n_empty"] == 24  # 자료가 없는 굴뚝도 오늘 온 칸 수(24)까지만 빈 칸


@pytest.mark.parametrize("focus", ["no_row", "no_signal", "empty"])
def test_every_focus_runs(pgdb, focus):
    assert _run(pgdb, focus=focus).status == "ok"


# ── 모델 도구로 연결(12-06): 실행기 경로 · 답 문장 · 에이전트 경로 ──
def _tool(pgdb, args):
    from app.tools.plan_call import Ctx, run_tool

    return run_tool("empty_cells", args, Ctx(PsycopgDb(pgdb.conn), NOW))


def test_runs_through_the_tool_runner_by_name_and_for_the_whole_country(pgdb):
    one = _tool(pgdb, {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "period": "date", "date": DAY})
    assert one.status == "ok" and one.summary["one_stack"] and one.rows[0]["n_empty"] == 5
    nat = _tool(pgdb, {"scope": "national", "period": "date", "date": DAY, "focus": "no_signal"})
    assert nat.rows[0]["stack_key"] == stack_key("S2", "1") and nat.summary["n_matched"] == 1


def test_the_sentence_says_counts_reasons_and_since_when_from_the_result(pgdb):
    from app.tools.render import render

    nat = render(_tool(pgdb, {"scope": "national", "period": "date", "date": DAY}))
    assert "굴뚝 5곳 중 3곳에 빈 칸이 있습니다" in nat and "다라화학㈜ 굴뚝 1 48칸(미수신 48)" in nat
    assert "2026-11-11 00:00부터 미수신 상태가 기간 끝까지 이어집니다" in nat
    one = render(_tool(pgdb, {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "period": "date", "date": DAY}))
    assert "48칸 중 5칸이 비었습니다(점검중 3·수신 기록 없음 2)" in one and "빈 구간: " in one
    foc = render(_tool(pgdb, {"scope": "national", "period": "date", "date": DAY, "focus": "inspection"}))
    assert "1곳에 점검중이 있습니다" in foc and "점검중 3칸(빈 칸 모두 5칸: 점검중 3·수신 기록 없음 2)" in foc


def test_the_data_agent_answers_gaps_questions_with_one_tool(pgdb, monkeypatch):
    from tests.test_orch import OrchBedrock, q, run

    monkeypatch.setenv("AGENT_ORCH", "1")
    bd = OrchBedrock(data=[[q("empty_cells", period="date", date=DAY)]])
    out = run(pgdb, bd, "어제 값 공백 많은 굴뚝 알려줘")
    assert [r["tool"] for r in out["results"]] == ["empty_cells"] and "빈 칸이 있습니다" in out["text"]
