"""조회 도구 시험: 실제 SQL을 임시 DB에서 실행한다(conftest.py 참고). 기대값은 합성 규칙에서 손으로 계산했다."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.tools import queries as q
from app.tools.core import PeriodError, Scope, find_sites, latest_as_of, norm_name, resolve_period
from tests.conftest import AS_OF, NOW, stack_key

S11 = Scope("stack", "가나에너지 굴뚝 1", stack_key=stack_key("S1", "1"))
S12 = Scope("stack", "가나에너지 굴뚝 2", stack_key=stack_key("S1", "2"))
NATIONAL = Scope("national", "전국")


def period(db, pid, day=None):
    return resolve_period(pid, NOW, latest_as_of(db), day)


# ── 기간 (DB 불필요) ──────────────────────────────────────────
class TestPeriod:
    def test_yesterday_is_48_slots_from_midnight_to_23_30(self):
        p = resolve_period("yesterday", NOW, AS_OF)
        assert (p.start, p.end, p.slots) == (datetime(2026, 11, 11), datetime(2026, 11, 12), 48)

    def test_today_is_cut_after_the_latest_slot(self):
        p = resolve_period("today", NOW, AS_OF)
        assert p.end == datetime(2026, 11, 12, 12, 0) and p.slots == 24  # 00:00 ~ 11:30 칸(11:30 칸까지 포함)

    def test_future_slots_are_not_counted_as_missing(self):
        late = resolve_period("today", datetime(2026, 11, 12, 23, 0), AS_OF)
        assert late.slots == 24

    def test_last_month_and_month(self):
        m = resolve_period("last_month", NOW, AS_OF)
        assert (m.start, m.end) == (datetime(2026, 10, 1), datetime(2026, 11, 1))
        assert resolve_period("month", NOW, AS_OF).start == datetime(2026, 11, 1)

    def test_date(self):
        p = resolve_period("date", NOW, AS_OF, "2026-11-10")
        assert (p.start, p.slots) == (datetime(2026, 11, 10), 48)
        assert resolve_period("date", NOW, AS_OF, date(2026, 11, 10)).start == p.start

    def test_errors(self):
        with pytest.raises(PeriodError):
            resolve_period("date", NOW, AS_OF)
        with pytest.raises(PeriodError):
            resolve_period("next_week", NOW, AS_OF)


def test_norm_name_drops_corporate_marks():
    assert norm_name("(주)가나 에너지") == norm_name("가나에너지㈜") == norm_name("주식회사 가나에너지") == "가나에너지"


# ── 대상 찾기 ─────────────────────────────────────────────────
class TestFind:
    def test_corporate_marks_and_spaces_do_not_matter(self, pgdb):
        assert [s["site_id"] for s in find_sites(pgdb, "가나에너지")] == ["S1"]
        assert [s["site_id"] for s in find_sites(pgdb, "(주) 가나에너지")] == ["S1"]
        assert [s["site_id"] for s in find_sites(pgdb, "다라화학")] == ["S2"]
        assert [s["site_id"] for s in find_sites(pgdb, "마바제철 주식회사")] == ["S3"]

    def test_partial_name_finds_candidates_in_order(self, pgdb):
        ids = [s["site_id"] for s in find_sites(pgdb, "에너지")]
        assert ids == ["S1"]
        assert find_sites(pgdb, "없는회사") == []

    def test_special_characters_are_data_not_sql(self, pgdb):
        assert find_sites(pgdb, "'; DROP TABLE ref.site; --") == []
        assert find_sites(pgdb, "%") == []  # LIKE 와일드카드가 아니라 글자로 본다
        assert len(find_sites(pgdb, "가나에너지")) == 1  # 표가 그대로 있다

    def test_find_tool_lists_stack_numbers(self, pgdb):
        r = q.find(pgdb, "가나")
        assert r.status == "ok" and {x["site_id"]: x["stacks"] for x in r.rows} == {"S1": "1, 2", "S5": ""}


# ── 한 굴뚝의 값 ──────────────────────────────────────────────
class TestStackValue:
    def test_mean_counts_used_excluded_and_missing(self, pgdb):
        r = q.stack_value(pgdb, S11, "nox", period(pgdb, "yesterday"), "mean", AS_OF)
        assert r.status == "ok"
        s = r.summary
        assert (s["n_used"], s["n_excluded"], s["n_missing"]) == (43, 3, 2)
        assert s["value"] == pytest.approx((60 + 55 + 41 * 20) / 43, abs=0.01)

    def test_max_min_and_peak_time(self, pgdb):
        p = period(pgdb, "yesterday")
        assert q.stack_value(pgdb, S11, "nox", p, "max", AS_OF).summary["value"] == 60.0
        assert q.stack_value(pgdb, S11, "nox", p, "min", AS_OF).summary["value"] == 20.0
        peak = q.stack_value(pgdb, S11, "nox", p, "peak_time", AS_OF).summary
        assert peak["at"] == datetime(2026, 11, 11, 12, 30) and peak["value"] == 60.0 and peak["n_same"] == 1
        assert peak["ratio_pct"] == 120.0

    def test_ratio_is_percent_of_the_limit(self, pgdb):
        s = q.stack_value(pgdb, S11, "nox", period(pgdb, "yesterday"), "ratio", AS_OF).summary
        assert s["max_ratio_pct"] == 120.0 and s["limit_value"] == 50.0

    def test_last_is_the_latest_valid_value(self, pgdb):
        s = q.stack_value(pgdb, S11, "nox", period(pgdb, "latest"), "last", AS_OF).summary
        assert s["at"] == AS_OF and s["value"] == 20.0 and s["ratio_pct"] == 40.0

    def test_no_valid_value_is_empty_and_explains_why(self, pgdb):
        s2 = Scope("stack", "다라화학 굴뚝 1", stack_key=stack_key("S2", "1"))
        r = q.stack_value(pgdb, s2, "nox", period(pgdb, "yesterday"), "mean", AS_OF)
        assert r.status == "empty"
        assert r.summary["excluded_reasons"][0]["reason"] == "미수신" and r.summary["excluded_reasons"][0]["n"] == 48

    def test_sox_is_separate_from_nox(self, pgdb):
        assert q.stack_value(pgdb, S11, "sox", period(pgdb, "yesterday"), "mean", AS_OF).summary["value"] == 5.0

    def test_bad_arguments_are_rejected(self, pgdb):
        p = period(pgdb, "yesterday")
        with pytest.raises(ValueError):
            q.stack_value(pgdb, S11, "voc", p, "mean", AS_OF)
        with pytest.raises(ValueError):
            q.stack_value(pgdb, S11, "nox", p, "mean; DROP TABLE x", AS_OF)
        with pytest.raises(ValueError):
            q.stack_value(pgdb, NATIONAL, "nox", p, "mean", AS_OF)


# ── 초과·근접 목록 ────────────────────────────────────────────
class TestListByCondition:
    def test_latest_uses_each_stacks_most_recent_value_not_the_24h_max(self, pgdb):
        """'지금'(latest): 기간 중 한 번 넘은 굴뚝이 아니라 가장 최근 정상 값이 넘은 굴뚝(signal·화면 첫 카드 숫자와 같은 정의, 2026-12-01)."""
        p = period(pgdb, "latest")
        latest = q.list_by_condition(pgdb, NATIONAL, "nox", p, "exceed", 90, AS_OF)
        assert latest.summary["basis"] == "latest"
        assert stack_key("S1", "1") not in [x["stack_key"] for x in latest.rows]  # 11-11 12:30에 120%였지만 가장 최근 값은 40%
        # 같은 기간을 최대로 보면(예전 동작) S1-1이 들어간다: 두 정의가 실제로 다르다는 것을 고정한다
        h24 = q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "h24"), "exceed", 90, AS_OF)
        assert h24.summary["basis"] == "max"

    def test_latest_counts_equal_signal_counts(self, pgdb):
        """첫 화면 카드의 숫자(signal과 같은 정의) = 그 카드를 눌렀을 때의 결과 수."""
        p = period(pgdb, "latest")
        sig = q.signal(pgdb, NATIONAL, "nox", p, AS_OF)
        ex = q.list_by_condition(pgdb, NATIONAL, "nox", p, "exceed", 90, AS_OF)
        near = q.list_by_condition(pgdb, NATIONAL, "nox", p, "near", 90, AS_OF)
        assert ex.summary["n_matched"] == sig.summary["counts"]["초과"]
        assert near.summary["n_matched"] == sig.summary["counts"]["근접"]

    def test_total_count_is_reported_even_when_rows_are_cut(self, pgdb):
        r = q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "near", 10, AS_OF, limit=1)
        assert r.summary["limited"] and len(r.rows) == 1 and r.summary["n_matched"] > 1
        assert any(f"{r.summary['n_matched']}곳 중" in n for n in r.notices)

    def test_exceed_lists_only_stacks_at_or_above_100_percent(self, pgdb):
        r = q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "exceed", 90, AS_OF)
        assert [x["stack_key"] for x in r.rows] == [stack_key("S1", "1")]
        row = r.rows[0]
        assert (row["max_ratio_pct"], row["max_value"], row["n_slots"]) == (120.0, 60.0, 2)
        assert (row["first_at"], row["last_at"]) == (datetime(2026, 11, 11, 12, 30), datetime(2026, 11, 11, 13, 0))
        assert r.summary["n_reporting"] == 3  # 값이 있었던 굴뚝: S1/1, S1/2, S3/1

    def test_near_excludes_the_ones_already_over(self, pgdb):
        r = q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "near", 90, AS_OF)
        assert [x["stack_key"] for x in r.rows] == [stack_key("S1", "2")]
        assert r.rows[0]["max_ratio_pct"] == 92.0

    def test_nothing_over_is_an_answer_not_an_error(self, pgdb):
        r = q.list_by_condition(pgdb, NATIONAL, "sox", period(pgdb, "yesterday"), "exceed", 90, AS_OF)
        assert r.status == "ok" and r.rows == [] and r.summary["n_listed"] == 0 and r.summary["n_reporting"] == 3

    def test_no_data_at_all_is_empty(self, pgdb):
        s4 = Scope("site", "사아정유", site_ids=["S4"])
        r = q.list_by_condition(pgdb, s4, "nox", period(pgdb, "yesterday"), "exceed", 90, AS_OF)
        assert r.status == "empty"

    def test_scope_narrows_the_list(self, pgdb):
        only_s3 = Scope("site", "마바제철", site_ids=["S3"])
        assert q.list_by_condition(pgdb, only_s3, "nox", period(pgdb, "yesterday"), "exceed", 90, AS_OF).rows == []
        region = Scope("region", "경기", region="경기")
        assert len(q.list_by_condition(pgdb, region, "nox", period(pgdb, "yesterday"), "exceed", 90, AS_OF).rows) == 1

    def test_limit_is_reported(self, pgdb):
        r = q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "near", 10, AS_OF, limit=1)
        # near는 100% 미만만: 임계 10 이상인 S1/2(92)·S3/1(20) 두 곳 중 높은 순 1곳만, 잘렸다고 알린다
        assert [x["stack_key"] for x in r.rows] == [stack_key("S1", "2")]
        assert r.summary["limited"] is True and any("1곳만" in n for n in r.notices)

    def test_bad_condition(self, pgdb):
        with pytest.raises(ValueError):
            q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "all", 90, AS_OF)


# ── 순위 ──────────────────────────────────────────────────────
class TestRank:
    def test_value_rank_high_to_low(self, pgdb):
        r = q.rank_stacks(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "max", "value", "high", 5, AS_OF)
        assert [(x["rank"], x["stack_key"], x["score"]) for x in r.rows] == [
            (1, stack_key("S1", "1"), 60.0), (2, stack_key("S1", "2"), 46.0), (3, stack_key("S3", "1"), 10.0)
        ]  # 값이 없던 굴뚝(S2·S4)은 순위에 없다

    def test_low_direction_and_top_n(self, pgdb):
        r = q.rank_stacks(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "max", "value", "low", 1, AS_OF)
        assert [x["stack_key"] for x in r.rows] == [stack_key("S3", "1")]

    def test_ratio_metric(self, pgdb):
        r = q.rank_stacks(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "max", "ratio", "high", 2, AS_OF)
        assert [x["score"] for x in r.rows] == [120.0, 92.0] and r.columns[2]["unit"] == "%"

    def test_mean(self, pgdb):
        r = q.rank_stacks(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "mean", "value", "high", 1, AS_OF)
        assert r.rows[0]["stack_key"] == stack_key("S1", "2") and r.rows[0]["score"] == 46.0  # S1/1 평균은 약 21.7

    def test_region_alias_and_scope(self, pgdb):
        r = q.rank_stacks(pgdb, Scope("region", "충북", region="충북"), "nox", period(pgdb, "today"), "max", "value", "high", 5, AS_OF)
        assert [x["stack_key"] for x in r.rows] == [stack_key("S2", "1")]  # 충북 = 충청북도

    def test_top_n_is_capped_and_arguments_are_checked(self, pgdb):
        p = period(pgdb, "yesterday")
        assert len(q.rank_stacks(pgdb, NATIONAL, "nox", p, "max", "value", "high", 999, AS_OF).rows) == 3
        for bad in ({"measure": "median"}, {"direction": "up"}, {"metric": "x"}):
            args = {"measure": "max", "metric": "value", "direction": "high", **bad}
            with pytest.raises(ValueError):
                q.rank_stacks(pgdb, NATIONAL, "nox", p, args["measure"], args["metric"], args["direction"], 5, AS_OF)


# ── 사업장·결측·수신·추이 ─────────────────────────────────────
class TestSiteAndQuality:
    def test_site_stacks_includes_stacks_without_data(self, pgdb):
        r = q.site_stacks(pgdb, Scope("site", "가나에너지", site_ids=["S1"]), "nox", period(pgdb, "yesterday"), "mean", AS_OF)
        assert [(x["subject"], x["n_used"]) for x in r.rows] == [("굴뚝 1", 43), ("굴뚝 2", 48)]
        none = q.site_stacks(pgdb, Scope("site", "다라화학", site_ids=["S2"]), "nox", period(pgdb, "yesterday"), "mean", AS_OF)
        assert none.rows[0]["note"] == "정상 관측 없음" and none.rows[0]["value"] is None

    def test_gap_runs_group_by_reason(self, pgdb):
        r = q.gap_runs(pgdb, S11, "nox", period(pgdb, "yesterday"), AS_OF)
        assert [(x["from"], x["to"], x["slots"], x["reason"]) for x in r.rows] == [
            (datetime(2026, 11, 11, 2, 30), datetime(2026, 11, 11, 4, 0), 3, "점검중"),  # 02:30·03:00·03:30 칸
            (datetime(2026, 11, 11, 4, 30), datetime(2026, 11, 11, 5, 30), 2, "수신 기록 없음"),  # 04:30·05:00 칸
        ]
        assert r.summary["n_gap_slots"] == 5 and r.summary["by_reason"] == {"점검중": 3, "수신 기록 없음": 2}

    def test_gap_runs_none(self, pgdb):
        r = q.gap_runs(pgdb, S12, "nox", period(pgdb, "yesterday"), AS_OF)
        assert r.rows == [] and r.notices

    def test_reception_missing_lists_stacks_without_any_valid_value(self, pgdb):
        r = q.reception(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "missing", AS_OF)
        assert sorted(x["stack_key"] for x in r.rows) == [stack_key("S2", "1"), stack_key("S4", "1")]

    def test_reception_rate(self, pgdb):
        r = q.reception(pgdb, Scope("site", "가나에너지", site_ids=["S1"]), "nox", period(pgdb, "yesterday"), "rate", AS_OF)
        by = {x["stack_key"]: x["rate_pct"] for x in r.rows}
        assert by[stack_key("S1", "1")] == round(100 * 43 / 48, 1) and by[stack_key("S1", "2")] == 100.0

    def test_trend_grains(self, pgdb):
        p = period(pgdb, "yesterday")
        assert len(q.trend(pgdb, S11, "nox", p, "slot", AS_OF).rows) == 46  # 행이 없는 2칸은 점이 없다
        hourly = q.trend(pgdb, S11, "nox", p, "hour", AS_OF).rows
        assert len(hourly) == 23 and hourly[0]["t"] == datetime(2026, 11, 11, 0, 0)  # 03시 시간대(03:00·03:30 칸)만 정상 값이 없다
        daily = q.trend(pgdb, S11, "nox", p, "day", AS_OF).rows
        assert len(daily) == 1 and daily[0]["t"] == datetime(2026, 11, 11)
        with pytest.raises(ValueError):
            q.trend(pgdb, S11, "nox", p, "week", AS_OF)

    def test_slot_trend_shows_status_rows_as_gaps(self, pgdb):
        rows = q.trend(pgdb, S11, "nox", period(pgdb, "yesterday"), "slot", AS_OF).rows
        bad = [x for x in rows if x["status"]]
        assert len(bad) == 3 and all(x["value"] is None and x["status"] == "점검중" for x in bad)

    def test_last_ok_and_status_help(self, pgdb):
        r = q.last_ok(pgdb, S11, "nox", AS_OF)
        assert r.summary["at"] == AS_OF and r.summary["minutes_ago"] == 0
        s2 = q.last_ok(pgdb, Scope("stack", "다라", stack_key=stack_key("S2", "1")), "nox", AS_OF)
        assert s2.summary["at"] == datetime(2026, 11, 12, 11, 30)  # 어제만 미수신, 오늘은 정상
        s4 = q.last_ok(pgdb, Scope("stack", "사아", stack_key=stack_key("S4", "1")), "nox", AS_OF)
        assert s4.status == "empty"
        help_ = q.status_help(pgdb)
        assert {"값", "미수신", "점검중"} <= {x["name"] for x in help_.rows}

    def test_to_dict_is_json_friendly(self, pgdb):
        import json

        r = q.stack_value(pgdb, S11, "nox", period(pgdb, "yesterday"), "peak_time", AS_OF)
        text = json.dumps(r.to_dict(), ensure_ascii=False)
        assert "2026-11-11T12:30" in text and r.to_dict()["meta"]["item"] == "NOx"


class TestExtreme:
    def test_rank_flags_extreme_values_and_says_so(self, pgdb):
        r = q.rank_stacks(pgdb, NATIONAL, "nox", period(pgdb, "date", "2026-11-10"), "max", "value", "high", 3, AS_OF)
        assert r.rows[0]["stack_key"] == stack_key("S3", "1") and r.rows[0]["score"] == 150.0 and r.rows[0]["extreme"] is True
        assert [x["extreme"] for x in r.rows[1:]] == [False, False]
        assert any("극단값" in n for n in r.notices)

    def test_list_flags_extreme_values(self, pgdb):
        r = q.list_by_condition(pgdb, NATIONAL, "nox", period(pgdb, "date", "2026-11-10"), "exceed", 90, AS_OF)
        assert [(x["stack_key"], x["extreme"]) for x in r.rows] == [(stack_key("S3", "1"), True)]
        from app.tools.render import render

        assert "극단값(기준의 200% 초과)" in render(r)

    def test_no_note_when_there_is_no_extreme_value(self, pgdb):
        r = q.rank_stacks(pgdb, NATIONAL, "nox", period(pgdb, "yesterday"), "max", "value", "high", 3, AS_OF)
        assert not any("극단값" in n for n in r.notices) and not any(x["extreme"] for x in r.rows)


def test_latest_as_of_respects_a_fixed_now(pgdb):
    """AGENT_FIXED_NOW로 과거 시점을 시험하면 '지금'(가장 최근 칸)도 그 시점까지의 칸이다. 안 주면 전체 최댓값."""
    assert latest_as_of(pgdb) == AS_OF
    earlier = datetime(2026, 11, 11, 12, 10)
    got = latest_as_of(pgdb, earlier)
    assert got is not None and got <= earlier and got < AS_OF
