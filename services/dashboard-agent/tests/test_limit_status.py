"""기준 대비 현황(12-06): 지금·기간 중 넘은 곳, 초과 횟수, 이어진 시간, 새로 넘음을 한 조회로.
시험 자료(conftest): 가나에너지 1 = 11-11 12:30 120% · 13:00 110%(초과 2칸, 1시간), 가나에너지 2 = 늘 92%(근접),
마바제철 1 = 11-10 12:00 300%(극단값 1칸), 최신 칸 11-12 11:30."""

from datetime import datetime

from app.tools.core import PsycopgDb, Scope, latest_as_of, resolve_period
from app.tools.queries_limit import limit_status
from app.tools.report_range import range_period
from tests.conftest import NOW, stack_key

NAT = Scope("national", "전국")


def _db(pgdb):
    db = PsycopgDb(pgdb.conn)
    return db, latest_as_of(db, NOW)


def _run(pgdb, period="date", day="2026-11-11", focus=None, condition="exceed", threshold=None, scope=NAT, rng=None):
    db, as_of = _db(pgdb)
    p = range_period(*rng, NOW, as_of) if rng else resolve_period(period, NOW, as_of, day)
    return limit_status(db, scope, "nox", p, focus, condition, threshold, as_of)


def keys(res):
    return [x["stack_key"] for x in res.rows]


def test_any_in_the_period_and_now_use_the_same_definitions_as_before(pgdb):
    any_ = _run(pgdb)  # 11-11 기간 중 최대
    assert any_.summary["focus"] == "any" and keys(any_) == [stack_key("S1", "1")]
    x = any_.rows[0]
    assert (x["max_ratio_pct"], x["max_at"], x["n_exceed_slots"], x["n_events"], x["longest_minutes"]) == (120.0, datetime(2026, 11, 11, 12, 30), 2, 1, 60)
    now = _run(pgdb, period="latest", day=None)  # 지금: 가장 최근 정상 값(11-12 11:30)으로는 넘은 곳 없음
    assert now.summary["focus"] == "now" and now.rows == [] and now.summary["counts"]["초과"] == 0
    near = _run(pgdb, period="latest", day=None, condition="near", threshold=90)
    assert keys(near) == [stack_key("S1", "2")] and near.rows[0]["latest_ratio_pct"] == 92.0


def test_count_and_duration_over_three_days(pgdb):
    cnt = _run(pgdb, period="h72", day=None, focus="count")
    assert keys(cnt) == [stack_key("S1", "1"), stack_key("S3", "1")]  # 둘 다 1번: 넘은 칸이 많은 쪽(2칸) 먼저
    assert cnt.summary["total_events"] == 2
    dur = _run(pgdb, period="h72", day=None, focus="duration")
    assert dur.rows[0]["longest_minutes"] == 60 and dur.rows[0]["longest_from"] == datetime(2026, 11, 11, 12, 30)
    assert "극단값" in " ".join(cnt.notices)  # 마바제철 300%


def test_an_exceed_running_to_the_end_of_the_period_says_since_when(pgdb):
    res = _run(pgdb, rng=("2026-11-11", "2026-11-11", "12:00", "13:30"), focus="now")  # 기간의 가장 최근 정상 값 13:00 = 110%
    assert keys(res) == [stack_key("S1", "1")] and res.rows[0]["exceeding_since"] == datetime(2026, 11, 11, 12, 30)


def test_new_exceed_compares_with_the_last_value_before_the_window(pgdb):
    res = _run(pgdb, rng=("2026-11-11", "2026-11-11", "12:00", "14:00"), focus="new")
    assert keys(res) == [stack_key("S1", "1")]
    assert res.rows[0]["before_ratio_pct"] == 40.0 and res.rows[0]["first_exceed_at"] == datetime(2026, 11, 11, 12, 30)


def test_one_stack_shows_its_facts_even_without_exceeding(pgdb):
    one = _run(pgdb, scope=Scope("stack", "가나에너지(주) 굴뚝 2", stack_key=stack_key("S1", "2")))
    assert len(one.rows) == 1 and one.rows[0]["state"] == "근접" and one.rows[0]["n_events"] == 0
    s1 = _run(pgdb, scope=Scope("stack", "가나에너지(주) 굴뚝 1", stack_key=stack_key("S1", "1")))
    assert s1.summary["runs"] == [{"from": datetime(2026, 11, 11, 12, 30), "to": datetime(2026, 11, 11, 13, 30), "minutes": 60, "max_ratio_pct": 120.0}]


def test_matches_the_pieces_the_old_tools_returned(pgdb):
    """같은 사실: 기준 넘은 곳(지금·기간), 초과 이력 횟수, 초과 지속 묶음, 밤사이 새로 초과."""
    from app.tools import queries as q
    from app.tools import queries_more as qm

    db, as_of = _db(pgdb)
    for pid, day in (("latest", None), ("date", "2026-11-11"), ("h72", None)):
        p = resolve_period(pid, NOW, as_of, day)
        for cond, thr in (("exceed", None), ("near", 90)):
            old = q.list_by_condition(db, NAT, "nox", p, cond, float(thr or 90), as_of)
            new = limit_status(db, NAT, "nox", p, None, cond, thr, as_of)
            assert sorted(x["stack_key"] for x in old.rows) == sorted(keys(new)), (pid, cond)
    p = resolve_period("h72", NOW, as_of, None)
    old_h = {x["stack_key"]: x["n_events"] for x in q.exceed_history(db, NAT, "nox", p, as_of).rows}
    assert old_h == {x["stack_key"]: x["n_events"] for x in limit_status(db, NAT, "nox", p, "count", "exceed", None, as_of).rows}
    s1 = Scope("stack", "", stack_key=stack_key("S1", "1"))
    old_d = q.exceed_duration(db, s1, "nox", p, as_of).rows
    assert [(r["from"], r["minutes"]) for r in old_d] == [(r["from"], r["minutes"]) for r in limit_status(db, s1, "nox", p, None, "exceed", None, as_of).summary["runs"]]
    start, end = datetime(2026, 11, 11, 12, 0), datetime(2026, 11, 11, 14, 0)
    old_o = [x["stack_key"] for x in qm.overnight(db, NAT, "nox", "h6", start, end, as_of).rows if "새로 초과" in str(x.get("event"))]
    assert old_o == keys(_run(pgdb, rng=("2026-11-11", "2026-11-11", "12:00", "14:00"), focus="new"))


# ── 모델 도구로 연결(12-06): 실행기 경로 · 답 문장 ──
def _tool(pgdb, args):
    from app.tools.plan_call import Ctx, run_tool

    return run_tool("limit_status", args, Ctx(PsycopgDb(pgdb.conn), NOW))


def test_sentences_follow_what_was_asked(pgdb):
    from app.tools.render import render

    any_ = render(_tool(pgdb, {"scope": "national", "period": "date", "date": "2026-11-11"}))
    assert "2026-11-11(수) 하루에 기준을 넘은 굴뚝은 1곳(사업장 1곳)입니다" in any_ and "가나에너지(주) 굴뚝 1 120.0%(2026-11-11 12:30)" in any_
    assert "(굴뚝 5곳: 초과 1 · 근접 1 · 정상 1 · 자료 없음 2, 기간 중 최대 기준)" in any_
    cnt = render(_tool(pgdb, {"scope": "national", "period": "h72", "look": "count"}))
    assert "초과는 모두 2번입니다" in cnt and "가나에너지(주) 굴뚝 1 1번(넘은 칸 2)" in cnt
    near = render(_tool(pgdb, {"scope": "national", "period": "latest", "condition": "near", "threshold": 90}))
    assert "지금(11:30 측정분) 기준의 90% 이상 100% 미만인 굴뚝은 1곳(사업장 1곳)입니다" in near
    one = render(_tool(pgdb, {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "period": "h72"}))
    assert "기간 최대 120.0%(2026-11-11 12:30), 초과 1번(넘은 칸 2 · 가장 긴 초과 1시간)" in one


def test_overnight_new_uses_the_same_window_as_the_card(pgdb):
    res = _tool(pgdb, {"scope": "national", "look": "new", "since": "midnight"})  # 11-12 00:00 ~ 11:30: 새로 넘은 곳 없음
    assert res.status == "ok" and res.rows == [] and res.meta.period_label.startswith("11-12 00:00")
