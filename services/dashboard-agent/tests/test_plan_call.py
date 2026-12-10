"""카드 폼의 칸(요청 계획) → 도구 호출(조회 조건 맞추기)과 문장 렌더러 시험."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.tools.core import ToolResult
from app.tools.plan_call import Ctx, PlanError, run_plan, split_name_code
from app.tools.render import render, render_details
from tests.conftest import NOW, stack_key


def run(db, card, args, favorites=None, **extra):
    return run_plan({"card": card, "args": args, **extra}, Ctx(db, NOW, favorites or []))


def via_card(db, card, args, favorites=None):
    """화면 카드 길(/agent/card와 같음): 카탈로그 검사·별칭 → 엔진 → 도구."""
    from app.tools.card_runner import run_card

    return run_card({"card": card, "args": args}, ctx=lambda: Ctx(db, NOW, favorites or []))


# ── 이름·번호 나누기 (DB 불필요) ──────────────────────────────
@pytest.mark.parametrize(
    "text,expected",
    [
        ("S-OIL 온산공장 59번 굴뚝", ("S-OIL 온산공장", "59")),
        ("가나에너지 굴뚝 3", ("가나에너지", "3")),
        ("가나에너지 27호기", ("가나에너지", "27")),
        ("가나에너지 2번", ("가나에너지", "2")),
        ("다라화학 3호 굴뚝", ("다라화학", "3")),
        ("다라화학 3호", ("다라화학", "3")),
        ("다라화학3호굴뚝", ("다라화학", "3")),
        ("금호석유화학㈜ 여수제1에너지", ("금호석유화학㈜ 여수제1에너지", None)),  # 이름 속 '호'는 번호가 아니다
        ("삼호제강 주식회사", ("삼호제강 주식회사", None)),
        ("제2호 가목", ("제2호 가목", None)),  # 법령 표기
        ("가나에너지", ("가나에너지", None)),
    ],
)
def test_split_name_code(text, expected):
    assert split_name_code(text) == expected


# ── 범위 해석 ─────────────────────────────────────────────────
class TestScope:
    def test_named_stack_with_number(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "period": "yesterday", "measure": "max"})
        assert r.status == "ok" and r.summary["value"] == 60.0 and "굴뚝 1" in r.title

    def test_screen_selected_stack_uses_the_identifier(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_selected", "target": "S1:2", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "ok" and r.summary["value"] == 46.0 and "굴뚝 2" in r.title

    def test_selected_without_target_asks_to_pick(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_selected", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "error" and "먼저 선택" in r.notices[0]

    def test_stack_of_a_site_with_several_stacks_asks_which(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "needs_input"
        assert [o["id"] for o in r.needs["options"]] == ["S1:1", "S1:2"] and r.needs["slot"] == "target"

    def test_picking_an_option_resubmits_with_target(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지", "target": "S1:2", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "ok" and "굴뚝 2" in r.title

    def test_ambiguous_site_name_asks_which_site(self, pgdb):
        r = run(pgdb, "site_view", {"scope": "site_named", "name": "가나", "pollutant": "nox", "period": "yesterday", "measure": "mean"})
        assert r.status == "needs_input"
        assert {o["id"] for o in r.needs["options"]} == {"S1", "S5"} and "화성시" in " ".join(o["label"] for o in r.needs["options"])

    def test_unknown_name_is_an_error_with_a_hint(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "없는회사 1번", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "error" and "찾지 못했습니다" in r.notices[0]

    def test_missing_stack_number_lists_the_real_ones(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 9번 굴뚝", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "needs_input" and "9번 굴뚝이 없습니다" in r.needs["message"]

    def test_single_stack_site_needs_no_number(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "마바제철", "pollutant": "nox", "period": "yesterday", "measure": "mean"})
        assert r.status == "ok" and r.summary["value"] == 10.0

    def test_region_and_unknown_region(self, pgdb):
        ok = run(pgdb, "attention", {"scope": "region", "region": "경기", "pollutant": "nox", "condition": "exceed", "period": "yesterday"})
        assert ok.status == "ok" and ok.title.startswith("경기")
        bad = run(pgdb, "attention", {"scope": "region", "region": "달나라", "pollutant": "nox", "condition": "exceed", "period": "yesterday"})
        assert bad.status == "error" and "달나라" in bad.notices[0]

    def test_favorites_by_site_and_by_stack_key(self, pgdb):
        args = {"scope": "favorites", "pollutant": "nox", "condition": "exceed", "period": "yesterday"}
        assert [x["stack_key"] for x in run(pgdb, "attention", args, favorites=["S1"]).rows] == [stack_key("S1", "1")]
        assert run(pgdb, "attention", args, favorites=[stack_key("S3", "1")]).rows == []  # S3는 초과 없음
        empty = run(pgdb, "attention", args, favorites=[])
        assert empty.status == "empty" and "즐겨찾기" in empty.notices[0]


# ── 카드별 호출 ───────────────────────────────────────────────
class TestCards:
    def test_attention_exceed_and_near(self, pgdb):
        base = {"scope": "national", "pollutant": "nox", "period": "yesterday"}
        assert [x["rank"] for x in run(pgdb, "attention", {**base, "condition": "exceed"}).rows] == [1]
        near = run(pgdb, "attention", {**base, "condition": "near", "threshold": 90})
        assert [x["stack_key"] for x in near.rows] == [stack_key("S1", "2")]

    def test_attention_is_measured_only_and_points_stage_words_to_forecast(self, pgdb):
        r = run(pgdb, "attention", {"scope": "national", "pollutant": "nox", "condition": "warning", "period": "today"})
        assert r.status == "error" and "곧 넘을 곳(AI 판정)" in r.notices[0]  # 단계(주의·경고)는 판정 도구(spec 324)

    def test_rank_defaults(self, pgdb):
        r = run(pgdb, "rank", {"scope": "national", "pollutant": "nox", "period": "yesterday", "measure": "max", "direction": "high", "top_n": 2})
        assert [(x["score"], x["ppm"]) for x in r.rows] == [(120.0, 60.0), (92.0, 46.0)] and r.summary["metric"] == "ratio"  # 기본은 기준 대비 %(12-07)
        v = run(pgdb, "rank", {"scope": "national", "pollutant": "nox", "period": "yesterday", "measure": "max", "direction": "high", "top_n": 2, "metric": "value"})
        assert [x["score"] for x in v.rows] == [60.0, 46.0] and "ppm" not in v.rows[0]

    def test_date_period(self, pgdb):
        r = run(pgdb, "rank", {"scope": "national", "pollutant": "nox", "period": "date", "date": "2026-11-10", "measure": "max", "direction": "high", "top_n": 1, "metric": "value"})
        assert r.status == "ok" and r.meta.period_label == "2026-11-10(화) 하루" and r.rows[0]["score"] == 150.0

    def test_date_period_without_date_is_a_clear_error(self, pgdb):
        r = run(pgdb, "rank", {"scope": "national", "pollutant": "nox", "period": "date", "measure": "max", "direction": "high", "top_n": 1})
        assert r.status == "error" and "날짜" in r.notices[0]

    def test_gaps_shows_slots_and_reasons(self, pgdb):  # why_empty는 같은 코드라 모델 도구에서 뺐다(spec 325, 카드 별칭은 gaps)
        args = {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "period": "yesterday"}
        r = run(pgdb, "gaps", args)
        assert r.summary["n_gap_slots"] == 5 and r.summary["by_reason"] == {"점검중": 3, "수신 기록 없음": 2}

    def test_reception(self, pgdb):
        r = run(pgdb, "reception", {"scope": "national", "pollutant": "nox", "period": "yesterday", "view": "missing"})
        assert {x["stack_key"] for x in r.rows} == {stack_key("S2", "1"), stack_key("S4", "1")}

    def test_trend_and_last_ok_and_margin(self, pgdb):
        base = {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox"}
        assert run(pgdb, "trend", {**base, "period": "yesterday", "grain": "day"}).summary["n_points"] == 1
        assert run(pgdb, "last_ok", base).summary["minutes_ago"] == 0
        m = run(pgdb, "margin", {**base, "period": "latest"})
        assert m.tool == "margin" and m.summary["margin_pct"] == 60.0 and m.summary["margin_ppm"] == 30.0

    def test_stack_summary_has_now_today_and_yesterday(self, pgdb):
        r = run(pgdb, "stack_summary", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox"})
        assert [x["label"] for x in r.rows] == ["지금 값", "오늘 최고", "어제 평균"]
        assert [x["value"] for x in r.rows] == [20.0, 20.0, pytest.approx(21.74, abs=0.01)]
        today = r.rows[1]  # 오늘 최고는 그 값이 나온 시각도 준다(12-07 운영)
        assert today["at"] is not None and today["at"].date() == NOW.date() and r.rows[2]["at"] is None

    def test_find_and_status_help_need_no_scope(self, pgdb):
        assert run(pgdb, "find", {"query": "마바"}).rows[0]["site_id"] == "S3"
        assert run(pgdb, "status_help", {}).status == "ok"


# ── 계획 검사 ─────────────────────────────────────────────────
class TestPlanChecks:
    def test_unknown_args_are_rejected(self, pgdb):
        with pytest.raises(PlanError, match="받지 않는 칸"):
            run(pgdb, "rank", {"scope": "national", "pollutant": "nox", "sql": "DROP TABLE x"})

    def test_args_must_be_a_mapping(self, pgdb):
        with pytest.raises(PlanError):
            run_plan({"card": "rank", "args": ["a"]}, Ctx(pgdb, NOW))

    def test_unavailable_pollutant_is_explained(self, pgdb):
        r = run(pgdb, "rank", {"scope": "national", "pollutant": "voc", "period": "yesterday", "measure": "max", "direction": "high", "top_n": 3})
        assert r.status == "error" and "NOx, SOx, 먼지(TSP)" in r.notices[0]

    def test_cards_without_tools_say_why(self, pgdb):
        # 기다리는 카드는 카탈로그의 waitFor를 안내하고 DB를 부르지 않는다(ctx를 만들면 실패하게 해서 확인)
        from app.tools.card_runner import run_card

        def no_db():
            raise AssertionError("기다리는 카드가 DB를 열었습니다")

        for card, wait in (("collection", "B 수집 실행 기록"), ("trust", "C 상태·정정 이력 계약")):  # forecast·alert_cause는 spec 324에서 연결
            r, prep = run_card({"card": card, "args": {}}, ctx=no_db)
            assert r.status == prep.status == "unsupported" and wait in r.notices[0], (card, r.notices)
        r, _ = run_card({"card": "no_such_card", "args": {}}, ctx=no_db)
        assert r.status == "error"

    def test_a_scope_needing_card_rejects_national(self, pgdb):
        r = run(pgdb, "value", {"scope": "national", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert r.status == "error"


# ── 렌더러 ────────────────────────────────────────────────────
class TestRender:
    def test_mean_sentence_has_numbers_counts_standard_and_as_of(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "period": "yesterday", "measure": "mean"})
        text = render(r)
        assert "NOx의 2026-11-11(수) 하루 평균은 21.74 ppm으로 기준 50.00 ppm의 43.5%(기준 이내)입니다. (사용 43건 · 상태 제외 3건 · 행 없음 2건)" in text
        assert text.count("니다") == 1 and "측정분 기준" not in text  # 한 문장. 끝난 기간(어제)은 기준 시각 줄을 붙이지 않는다(12-07 운영: '어제 값인데 오늘 날짜')
        now = render(run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "period": "today", "measure": "mean"}))
        assert now.endswith("2026-11-12 11:30 측정분 기준")  # 지금이 들어간 기간은 그대로(시각 줄은 끝맺음 없이, 12-05)

    def test_over_limit_sentence(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "period": "yesterday", "measure": "peak_time"})
        assert "가장 높은 값은 2026-11-11 12:30의 60.00 ppm으로 기준 50.00 ppm의 120.0%(기준 초과)입니다." in render(r)

    def test_list_sentences(self, pgdb):
        base = {"scope": "national", "pollutant": "nox", "period": "yesterday"}
        assert "허용기준을 넘은 굴뚝은 1곳(사업장 1곳)입니다. (정상 값이 있던 굴뚝 3곳 중)" in render(run(pgdb, "attention", {**base, "condition": "exceed"}))
        none = render(run(pgdb, "attention", {"scope": "national", "pollutant": "sox", "period": "yesterday", "condition": "exceed"}))
        assert "굴뚝은 없습니다. (정상 값이 있던 굴뚝 3곳 중)" in none

    def test_needs_and_errors_use_their_own_messages(self, pgdb):
        needs = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지", "pollutant": "nox", "period": "latest", "measure": "last"})
        assert render(needs) == "가나에너지(주)의 어느 굴뚝입니까?"
        assert "찾지 못했습니다" in render(run(pgdb, "value", {"scope": "stack_named", "name": "없음", "pollutant": "nox", "period": "latest", "measure": "last"}))

    def test_empty_value_explains_the_status(self, pgdb):
        r = run(pgdb, "value", {"scope": "stack_named", "name": "다라화학", "pollutant": "nox", "period": "yesterday", "measure": "mean"})
        assert "정상 숫자 관측이 없어" in render(r) and "미수신 48칸" in render(r)

    def test_margin_sentence(self, pgdb):
        r = run(pgdb, "margin", {"scope": "stack_selected", "target": "S1:2", "pollutant": "nox", "period": "latest"})
        assert "허용기준의 92.0%" in render(r) and "기준까지 8.0%(약 4.00 ppm) 남았습니다" in render(r)

    def test_every_handler_result_renders_to_text(self, pgdb):
        for card, args in [
            ("gaps", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox", "period": "yesterday"}),
            ("reception", {"scope": "national", "pollutant": "nox", "period": "yesterday", "view": "rate"}),
            ("trend", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox", "period": "h24", "grain": "hour"}),
            ("last_ok", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox"}),
            ("site_view", {"scope": "site_named", "name": "가나에너지", "pollutant": "nox", "period": "yesterday", "measure": "mean"}),
            ("find", {"query": "가나"}),
            ("status_help", {}),
        ]:
            res = run(pgdb, card, args)
            assert isinstance(res, ToolResult) and res.status in ("ok", "empty"), (card, res.status, res.notices)
            assert render(res), card


def test_find_ignores_a_stack_number_suffix_in_the_query(pgdb):
    from app.tools.plan_call import Ctx, run_plan
    from tests.conftest import NOW

    r = run_plan({"card": "find", "args": {"query": "가나에너지 1번 굴뚝"}}, Ctx(pgdb, NOW, []))
    assert r.status == "ok" and any("가나에너지" in row["name"] for row in r.rows)


# ── 1단계 카드: 사업장 정보 · 시점 찾기(when) ───────────────────────────
def test_site_info_lists_stacks_with_the_latest_limits(pgdb):
    r = run(pgdb, "site_info", {"scope": "site_named", "name": "가나에너지"})
    assert r.status == "ok" and "가나에너지" in r.title
    assert [x["stack"] for x in r.rows] == ["굴뚝 1", "굴뚝 2"]
    assert r.rows[0]["nox_limit"] == 50.0 and r.rows[0]["sox_limit"] == 100.0  # 시험 자료의 허용기준
    assert r.summary["n_stacks"] == 2 and r.summary["region"] == "경기도 화성시"
    assert "굴뚝 2개" in render(r)


def test_site_info_for_a_site_without_stacks_is_ok_but_empty_of_rows(pgdb):
    r = run(pgdb, "site_info", {"scope": "site_named", "name": "가나화학"})
    assert r.status == "ok" and r.rows == [] and r.summary["n_stacks"] == 0


def test_when_card_answers_the_peak_time_with_the_value_tool(pgdb):
    # 예전 '시점 찾기'(when)는 '값·시점' 카드의 별칭: value 도구 + measure=peak_time
    r, prep = via_card(pgdb, "when", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "period": "yesterday", "find": "peak"})
    assert prep.tool == "value" and prep.args["measure"] == "peak_time" and r.status == "ok"
    plain = run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "period": "yesterday", "measure": "peak_time"})
    assert r.rows == plain.rows and r.summary == plain.summary  # 같은 도구의 같은 답
    assert "2026-11-11 12:30의 60.00 ppm" in render(r)


def test_when_card_rise_is_not_available_yet_and_unknown_fields_are_refused(pgdb):
    # '넘기 시작한 시각'(rise·level)은 칸째 없앴다: 별칭이 find·level을 버리고 가장 높았던 시각으로 연다
    r, prep = via_card(pgdb, "when", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "period": "yesterday", "find": "rise", "level": 30})
    assert prep.status == "ok" and "find" not in prep.args and "level" not in prep.args and r.status == "ok"
    bad, prep = via_card(pgdb, "when", {"scope": "stack_named", "name": "가나에너지 1번", "bogus": 1})
    assert bad.status == prep.status == "error" and any("받지 않는 칸" in n for n in bad.notices)
    with pytest.raises(PlanError):  # 도구를 직접 부르는 길(run_plan)도 모르는 칸을 막는다
        run(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번", "bogus": 1})


# ── 2단계 카드: 신호등·즐겨찾기·지역 현황·초과 이력·초과 지속 시간·제외 ───────────
def test_signal_counts_levels_over_a_day_with_the_max_ratio(pgdb):
    r = run(pgdb, "signal", {"scope": "national", "pollutant": "nox", "period": "yesterday"})
    assert r.status == "ok" and r.summary["counts"] == {"초과": 1, "근접": 1, "정상": 1, "자료 없음": 2}
    assert [x["level"] for x in r.rows] == ["초과", "근접", "자료 없음", "자료 없음"]  # 정상은 목록에서 뺀다
    assert r.rows[0]["ratio_pct"] == 120.0 and "초과 1곳" in render(r) and "정상 1곳" in render(r)


def test_signal_latest_uses_the_most_recent_value_not_the_day_peak(pgdb):
    r = run(pgdb, "signal", {"scope": "national", "pollutant": "nox", "period": "latest"})
    assert r.summary["counts"] == {"초과": 0, "근접": 1, "정상": 3, "자료 없음": 1} and r.summary["basis"] == "latest"


def test_region_view_and_favorites_use_the_same_signal_with_their_own_scope(pgdb):
    # 예전 '지역 현황'·'내 즐겨찾기'는 '신호등' 카드의 별칭: 같은 signal 도구에 범위만 다르다
    r, prep = via_card(pgdb, "region_view", {"region": "경기", "pollutant": "nox", "period": "yesterday"})
    assert (prep.tool, prep.args["scope"]) == ("signal", "region") and r.summary["n_stacks"] == 3 and r.summary["counts"]["초과"] == 1
    f, prep = via_card(pgdb, "favorites", {"pollutant": "nox", "period": "yesterday"}, favorites=["S1"])
    assert (prep.tool, prep.args["scope"]) == ("signal", "favorites") and f.summary["n_stacks"] == 2 and "즐겨찾기" in f.title
    assert via_card(pgdb, "favorites", {}, favorites=[])[0].status == "empty"
    assert via_card(pgdb, "region_view", {"pollutant": "nox"})[0].status == "error"  # 지역을 안 정함
    # 별칭이 범위를 정하므로 예전 즐겨찾기 계획에 다른 범위가 실려 와도 즐겨찾기로 본다
    assert via_card(pgdb, "favorites", {"scope": "national"}, favorites=["S1"])[1].args["scope"] == "favorites"


def test_exceed_history_counts_runs_not_slots(pgdb):
    r = run(pgdb, "exceed_history", {"scope": "national", "pollutant": "nox", "period": "month"})
    assert r.status == "ok" and r.summary["n_reporting"] == 4 and r.summary["n_exceeding"] == 2 and r.summary["total_events"] == 2
    top = r.rows[0]
    assert top["n_events"] == 1 and top["n_slots"] == 2 and top["n_days"] == 1 and top["max_ratio_pct"] == 120.0  # 이어진 2칸은 1번
    assert "허용기준을 넘었고" in render(r)
    none = run(pgdb, "exceed_history", {"scope": "site_named", "name": "다라화학", "pollutant": "nox", "period": "yesterday"})
    assert none.status == "empty" and none.rows == []  # 그날은 정상 값이 없었다


def test_exceed_duration_is_minutes_of_the_consecutive_slots(pgdb):
    r = run(pgdb, "exceed_duration", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "period": "yesterday"})
    assert r.status == "ok" and r.summary == {"n_events": 1, "total_minutes": 60, "longest_minutes": 60}
    assert r.rows[0]["minutes"] == 60 and "60분" in render(r)
    quiet = run(pgdb, "exceed_duration", {"scope": "stack_named", "name": "가나에너지 2번", "pollutant": "nox", "period": "yesterday"})
    assert quiet.status == "ok" and quiet.summary["n_events"] == 0 and "넘은 칸이 없습니다" in render(quiet)


def test_excluded_counts_status_rows_but_not_missing_rows(pgdb):
    r = run(pgdb, "excluded", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "period": "yesterday"})
    assert r.status == "ok" and r.summary["n_slots"] == 3 and r.rows[0]["minutes"] == 90  # 점검 3칸. 행이 없는 2칸은 gaps의 일이다
    site = run(pgdb, "excluded", {"scope": "site_named", "name": "다라화학", "pollutant": "nox", "period": "yesterday"})
    assert site.summary["n_slots"] == 48 and "48칸" in render(site)
    nat = run(pgdb, "excluded", {"scope": "national", "pollutant": "nox", "period": "yesterday"})  # 2026-12-05: 전국도 받는다(굴뚝별 칸 수 순)
    assert nat.status == "ok" and nat.summary["group_by"] == "stack" and nat.rows[0]["slots"] == 48 and "다라화학" in nat.rows[0]["group"]


# ── 2단계 뒷부분: 비교 · 밤새 변화 · 같은 지역 위치 · 측정기 이상 단서 ──────────────────
def run_at(db, now, card, args, favorites=None):
    from datetime import datetime  # noqa: F401

    return run_plan({"card": card, "args": args}, Ctx(db, now, favorites or []))


def _dt(*a):
    from datetime import datetime

    return datetime(*a)


def test_compare_two_periods_of_one_stack_gives_the_difference_b_minus_a(pgdb):
    r = run(pgdb, "compare", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "compare_by": "period", "period_a": "yesterday", "period_b": "today", "measure": "mean"})
    assert r.status == "ok" and [x["label"] for x in r.rows] == ["A", "B"]
    assert (r.summary["value_a"], r.summary["value_b"], r.summary["diff"], r.summary["diff_pct"]) == (21.74, 20.0, -1.74, -8.0)  # 정상 43칸: 20이 41칸 + 60 + 55
    assert "B가 A보다 1.74 ppm(8.0%) 낮습니다" in render(r)


def test_compare_two_stacks_for_the_same_period(pgdb):
    r = run(pgdb, "compare", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "compare_by": "target", "name_b": "가나에너지 2번", "period": "yesterday", "measure": "mean"})
    assert r.status == "ok" and r.summary["value_a"] == 21.74 and r.summary["value_b"] == 46.0 and r.summary["diff"] == 24.26 and not r.summary["same_target"]
    assert [x["subject"] for x in r.rows] == ["가나에너지(주) 굴뚝 1", "가나에너지(주) 굴뚝 2"]


def test_compare_needs_a_clear_second_target_and_only_known_measures(pgdb):
    # 두 번째 이름이 모호하면 오류가 아니라 후보를 고르게 한다(칸 target_b, 2026-12-03)
    base = {"scope": "stack_named", "name": "가나에너지 1번", "compare_by": "target", "period": "yesterday"}
    ambiguous = run(pgdb, "compare", {**base, "name_b": "가나"})
    assert ambiguous.status == "needs_input" and ambiguous.needs["slot"] == "target_b" and ambiguous.needs["message"].startswith("비교할 두 번째 대상")
    assert {o["id"] for o in ambiguous.needs["options"]} >= {"S1", "S5"}
    site = run(pgdb, "compare", {**base, "name_b": "가나", "target_b": "S1"})  # 사업장을 고르면 굴뚝 번호를 다시 고르게 한다
    assert site.status == "needs_input" and site.needs["slot"] == "target_b" and {o["id"] for o in site.needs["options"]} == {"S1:1", "S1:2"}
    chosen = run(pgdb, "compare", {**base, "name_b": "가나", "target_b": "S1:2", "pollutant": "nox", "measure": "mean"})
    assert chosen.status == "ok" and chosen.summary["value_b"] == 46.0
    assert run(pgdb, "compare", {"scope": "stack_named", "name": "가나에너지 1번", "compare_by": "target", "period": "yesterday"}).status == "error"  # 두 번째 이름이 없다
    assert run(pgdb, "compare", {"scope": "stack_named", "name": "가나에너지 1번", "measure": "median"}).status == "error"
    empty_side = run(pgdb, "compare", {"scope": "stack_named", "name": "다라화학", "pollutant": "nox", "compare_by": "period", "period_a": "yesterday", "period_b": "today"})
    assert empty_side.status == "ok" and empty_side.rows[0]["value"] is None and empty_side.rows[1]["value"] == 30.0 and empty_side.summary["diff"] is None  # 어제는 하루 종일 미수신: 0이 아니라 없음
    assert "차이를 말씀드릴 수 없습니다" in render(empty_side)


def test_overnight_finds_new_exceed_and_new_missing(pgdb):
    r = run_at(pgdb, _dt(2026, 11, 11, 15, 0), "overnight", {"scope": "national", "pollutant": "nox", "since": "h6"})
    assert r.status == "ok" and r.summary["counts"] == {"새로 초과": 1, "기준 아래로 내려옴": 0, "새로 미수신": 1}
    by = {x["event"]: x for x in r.rows}
    assert by["새로 초과"]["subject"] == "가나에너지(주) 굴뚝 1" and by["새로 초과"]["before_pct"] == 40.0 and by["새로 초과"]["first_exceed"].strftime("%H:%M") == "12:30"
    assert by["새로 미수신"]["subject"].startswith("다라화학") and by["새로 미수신"]["subject"].endswith("굴뚝 1")  # 직전엔 정상 값이 있었고(11-10) 창 안(09~15시)에는 한 번도 없다
    assert "새로 기준을 넘은 곳 1곳" in render(r) and "정상 수신이 끊긴 곳 1곳" in render(r)


def test_overnight_finds_stacks_that_came_back_below_the_limit(pgdb):
    r = run_at(pgdb, _dt(2026, 11, 11, 19, 0), "overnight", {"scope": "national", "pollutant": "nox", "since": "h6"})
    assert r.summary["counts"] == {"새로 초과": 0, "기준 아래로 내려옴": 1, "새로 미수신": 1}
    down = next(x for x in r.rows if x["event"] == "기준 아래로 내려옴")
    assert down["subject"] == "가나에너지(주) 굴뚝 1" and down["before_pct"] == 120.0 and down["now_pct"] == 40.0  # 직전 마지막 값 12:30의 120% → 지금 40%


def test_overnight_windows_and_unknown_since(pgdb):
    from app.tools.queries_more import overnight_window

    now, as_of = _dt(2026, 11, 12, 11, 40), _dt(2026, 11, 12, 11, 30)
    assert overnight_window("evening", now, as_of) == (_dt(2026, 11, 11, 18, 0), _dt(2026, 11, 12, 11, 40))  # 끝은 min(최신 칸 다음, 지금)
    assert overnight_window("midnight", now, as_of)[0] == _dt(2026, 11, 12, 0, 0)
    assert overnight_window("h6", now, as_of) == (_dt(2026, 11, 12, 5, 40), _dt(2026, 11, 12, 11, 40))
    assert overnight_window("evening", _dt(2026, 11, 12, 13, 0), as_of)[1] == _dt(2026, 11, 12, 12, 0)  # 자료가 늦으면 최신 칸 다음에서 끝난다
    assert run(pgdb, "overnight", {"scope": "national", "since": "week"}).status == "error"


def test_position_in_the_region_is_a_rank_without_judging():
    from app.tools.queries_more import position_in

    assert position_in([10.0, 20.0, 30.0], 20.0) == {"rank": 2, "n": 3, "median": 20.0, "min": 10.0, "max": 30.0}


def test_region_compare_says_so_when_there_are_too_few_sites(pgdb):
    r = run(pgdb, "region_compare", {"scope": "site_named", "name": "가나에너지", "pollutant": "nox", "period": "yesterday"})
    assert r.status == "ok" and r.summary["few"] and r.summary["n"] == 1 and r.summary["mine_pct"] == 69.1  # (1870 + 4416) / 91칸
    assert any("시·도 단위" in n for n in r.notices) and "비교할 수 있는 사업장이 1곳뿐" in render(r)
    none = run(pgdb, "region_compare", {"scope": "site_named", "name": "사아정유", "pollutant": "nox", "period": "yesterday"})
    assert none.status == "empty" and "정상 숫자 관측이 없어" in none.notices[0]


def test_device_suspect_flags_a_long_flat_run_and_does_not_judge(pgdb):
    r = run(pgdb, "device_suspect", {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox", "period": "yesterday"})
    assert r.status == "ok" and [c["check"] for c in r.rows] == ["같은 값이 이어짐", "0이 이어짐", "상태 코드로 빠진 칸", "기준의 200%를 넘는 극단값"]
    flat = r.rows[0]
    assert flat["result"] == "확인 필요" and "20 ppm으로 21칸(630분)" in flat["detail"]  # 13:30~23:30
    assert [c["result"] for c in r.rows[1:]] == ["단서 없음", "단서 없음", "단서 없음"]  # 점검 3칸은 기준(4칸)보다 적다
    assert "판정하지" in " ".join(r.notices) and "단서가 있습니다" in render(r)


def test_device_suspect_flags_status_growth_and_extreme_values(pgdb):
    status = run(pgdb, "device_suspect", {"scope": "stack_named", "name": "다라화학", "pollutant": "nox", "period": "h72"})
    assert status.status == "ok" and next(c for c in status.rows if c["check"] == "상태 코드로 빠진 칸")["result"] == "확인 필요"  # 어제 하루 종일 48칸, 바로 앞 기간 0칸
    ext = run(pgdb, "device_suspect", {"scope": "stack_named", "name": "마바제철", "pollutant": "nox", "period": "h72"})
    assert next(c for c in ext.rows if c["check"] == "기준의 200%를 넘는 극단값")["result"] == "확인 필요"  # 11-10 12:00의 150(기준의 300%)
    assert run(pgdb, "device_suspect", {"scope": "stack_named", "name": "사아정유", "pollutant": "nox"}).status == "empty"


# ── 리포트 카드(spec 322): 운영 요약 리포트 · 이번 달 성적표 · 민원 대응 한 장 ──────────────
def test_prior_period_is_the_same_length_before_with_month_special_cases():
    from app.tools.core import resolve_period
    from app.tools.report import prior_period

    y = resolve_period("yesterday", _dt(2026, 11, 12, 11, 40), _dt(2026, 11, 12, 11, 30))
    assert (prior_period(y).start, prior_period(y).end) == (_dt(2026, 11, 10), _dt(2026, 11, 11))
    m = resolve_period("month", _dt(2026, 11, 12, 11, 40), _dt(2026, 11, 12, 11, 30))
    pm = prior_period(m)
    assert (pm.start, pm.end) == (_dt(2026, 10, 1), _dt(2026, 10, 12, 12, 0)) and "지난달 같은 일수" in pm.label  # 이번 달 1일~11일 12시 ↔ 지난달 같은 일수
    lm = resolve_period("last_month", _dt(2026, 11, 12, 11, 40), _dt(2026, 11, 12, 11, 30))
    assert (prior_period(lm).start, prior_period(lm).end) == (_dt(2026, 9, 1), _dt(2026, 10, 1))


def test_week_is_the_last_seven_completed_days():
    from app.tools.core import resolve_period

    w = resolve_period("week", _dt(2026, 11, 12, 11, 40), _dt(2026, 11, 12, 11, 30))
    assert (w.start, w.end, w.slots) == (_dt(2026, 11, 5), _dt(2026, 11, 12), 336) and "지난 7일" in w.label


def test_daily_report_numbers_are_made_by_code_and_missing_is_not_zero(pgdb):
    r = run(pgdb, "report", {"scope": "national", "kind": "daily"})
    assert r.status == "ok" and r.tool == "period_report"
    sec = r.summary["sections"]
    ov, rc, pk, ex = sec["overview"], sec["reception"], sec["peaks"], sec["exceed"]
    assert ov["n_stacks"] == 5 and ov["expected_slots"] == 48 and ov["used_slots"] == {"nox": 139, "sox": 144} and not ov["in_progress"]
    assert rc["rate"] == {"nox": 57.9, "sox": 60.0} and rc["n_no_valid"] == 2  # 어제 하루 종일 미수신인 굴뚝과 관측이 없는 굴뚝
    assert (pk["nox"]["value"], pk["nox"]["subject"], pk["nox"]["at"].strftime("%H:%M")) == (60.0, "가나에너지(주) 굴뚝 1", "12:30")
    assert ex["nox"]["slots"] == 2 and ex["nox"]["hours"] == 1.0 and ex["nox"]["stacks"] == 1 and ex["sox"]["slots"] == 0
    assert sec["gaps_top"][0]["minutes"] == 1440 and sec["gaps_top"][0]["subject"].startswith("다라화학")
    nox = sec["change"]["items"]["nox"]
    assert (nox["rate_prev"], nox["rate_now"], nox["max_prev"], nox["max_now"], nox["exceed_prev"], nox["exceed_now"]) == (80.0, 57.9, 150.0, 60.0, 1, 2)  # 11-10 대비
    first, second, last = r.rows[0], r.rows[1], r.rows[-1]
    assert first["subject"] == "가나에너지(주) 굴뚝 1" and (first["nox_max"], first["nox_mean"], first["nox_limit"], first["nox_rate"], first["nox_exceed"], first["nox_gap_min"]) == (60.0, 21.74, 50.0, 89.6, 2, 150)
    # 12-09: 초과 다음은 기간 최고 기준 대비 % 순(92% 굴뚝 2가 하루 종일 미수신보다 앞), 값이 하나도 없는 굴뚝은 맨 아래 한 줄로 묶는다
    assert second["subject"] == "가나에너지(주) 굴뚝 2" and second["nox_max"] == 46.0
    assert last["subject"] == "값 없는 굴뚝 2곳(대표 다라화학㈜ 굴뚝 1)" and last["no_data"] == 2  # 대표 = 덜 빈 곳(미수신 행이라도 들어온 다라화학, 행이 아예 없는 사아정유보다 앞)
    assert last["no_data_members"] == ["다라화학㈜ 굴뚝 1", "사아정유 굴뚝 1"] and last["nox_max"] is None and last["nox_rate"] == 0.0  # 값이 없는 칸은 0이 아니라 None
    assert len(r.rows) == 4 and len(r.summary["csv_rows"]) == 5  # 표는 묶은 줄, CSV는 굴뚝마다 한 줄


def test_report_text_carries_the_basis_the_delay_note_and_the_disclaimer(pgdb):
    text = full(run(pgdb, "report", {"scope": "national", "kind": "daily"}))
    for want in ("정상 수신률은 NOx 57.9%, SOx 60.0%", "정상 값이 한 번도 없던 굴뚝은 2곳", "NOx 최고값은 60.00 ppm", "허용기준 100% 이상인 NOx 30분 칸은 2칸(1.0시간)", "NOx 수신률 80.0%→57.9%",
                 "허용기준 100% 이상인 30분 칸", "약 70분 늦게", "참고용이며 법적 효력이 없습니다", "2026-11-12 11:30"):
        assert want in text, want


def test_report_kinds_map_to_periods_and_unsupported_kinds_say_why(pgdb):
    assert "(진행 중)" in render(run(pgdb, "report", {"scope": "national", "kind": "today"}))
    w = run(pgdb, "report", {"scope": "national", "kind": "weekly"})
    assert "지난 7일" in w.meta.period_label and any("2026-11-10부터" in n for n in w.notices)  # 자료가 쌓인 기간 안내
    assert "이번 달" in run(pgdb, "report", {"scope": "national", "kind": "monthly"}).meta.period_label
    assert "지난달" in run(pgdb, "report", {"scope": "national", "kind": "last_month"}).meta.period_label
    h = run(pgdb, "report", {"scope": "national", "kind": "handover"})
    assert h.status == "unsupported" and "준비 중" in h.notices[0]
    assert run(pgdb, "report", {"scope": "national", "kind": "nope"}).status == "error"
    assert run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "daily"}).status == "ok"  # 굴뚝 하나도 만든다


def test_report_for_a_scope_without_stacks_is_empty_and_the_report_has_no_judgement_words(pgdb):
    assert run(pgdb, "report", {"scope": "region", "region": "경기", "kind": "daily"}).status == "ok"
    text = render(run(pgdb, "report", {"scope": "national", "kind": "daily"}))
    assert not any(w in text for w in ("경고 단계", "정상 상태", "위험", "안전합니다"))  # 판정·상태 문구는 만들지 않는다(FR-8)


def test_csv_columns_follow_the_confirmed_o3_choice(pgdb):
    from app.tools.report import period_report_columns

    labels = [c["label"] for c in period_report_columns()]
    assert labels[0] == "굴뚝(사업장·번호)" and len(labels) == 1 + 2 * 7
    for n in ("NOx", "SOx"):
        for want in ("최고값", "평균", "허용기준", "수신률", "초과 칸 수", "결측 시간", "마지막 정상 수신"):
            assert f"{n} {want}" in labels
    assert not any("지역" in x for x in labels)  # 지역 열은 넣지 않는다


def test_month_card_puts_this_period_next_to_the_prior_one(pgdb):
    r = run(pgdb, "month_card", {"scope": "national", "pollutant": "nox", "period": "month"})
    assert r.status == "ok" and r.summary["events_now"] == 2 and r.summary["events_prev"] == 0 and r.summary["max_now"] == 150.0 and r.summary["max_prev"] is None
    top = r.rows[0]
    assert top["subject"] == "가나에너지(주) 굴뚝 1" and top["events_now"] == 1 and top["exceed_now"] == 2 and top["max_prev"] is None and top["rate_prev"] is None
    assert any("2026-11-10부터" in n for n in r.notices) and "(비교 기간 2026-10 지난달 같은 일수)" in render(r)


def test_complaint_sheet_lists_values_limits_data_states_and_the_source_time(pgdb):
    r = run(pgdb, "complaint", {"scope": "site_named", "name": "가나에너지", "pollutant": "nox", "period": "yesterday"})
    assert r.status == "ok" and [x["subject"] for x in r.rows] == ["가나에너지(주) 굴뚝 1", "가나에너지(주) 굴뚝 2"]
    a, b = r.rows
    assert (a["peak_value"], a["peak_at"].strftime("%H:%M"), a["limit"], a["peak_ratio_pct"], a["n_ok"], a["n_excluded"], a["n_missing"], a["last_ok"].strftime("%H:%M")) == (60.0, "12:30", 50.0, 120.0, 43, 3, 2, "23:30")
    assert (b["peak_value"], b["peak_ratio_pct"], b["n_ok"], b["n_excluded"], b["n_missing"]) == (46.0, 92.0, 48, 0, 0)
    assert sum(r.summary["excluded_reasons"].values()) == 3 and len(r.summary["excluded_reasons"]) == 1  # 점검 3칸(행이 없는 2칸은 상태 이유에 넣지 않는다)
    text = render(r)
    assert "상태 코드로 빠진 칸은" in text and "행이 없는 칸은 수신 기록 없음" in text and "참고용이며 법적 효력이 없습니다" in text and "2026-11-12 11:30" in text
    assert run(pgdb, "complaint", {"scope": "national"}).status == "error"  # 사업장을 정해야 한다


def test_report_for_one_stack_uses_single_stack_sentences(pgdb):
    r = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "daily"})
    assert r.status == "ok" and r.summary["sections"]["overview"]["single"] and len(r.rows) == 1
    text = full(r)
    for want in ("정상 수신률은 NOx 89.5%(43/48칸), SOx 100.0%(48/48칸)입니다.", "NOx 최고값은 60.00 ppm이고 2026-11-11 12:30에 나왔습니다.",
                 "허용기준 100% 이상인 30분 칸은 NOx 2칸(1.0시간)이고 SOx는 없습니다.", "값이 비어 있던 시간은 NOx 2시간 30분이고 SOx는 없습니다.", "직전 기간(11-10 하루)"):
        assert want in text, want
    details = "\n".join(render_details(r))
    assert not any(w in details for w in ("1곳", "0곳", "가장 많은 곳", "굴뚝 1에서"))  # 여러 굴뚝용 말을 쓰지 않는다
    assert "\n".join(render_details(r)).count("2026-11-12 11:30") == 1  # 자료 기준 시각을 두 번 쓰지 않는다


def test_report_peak_ties_say_so_and_do_not_depend_on_rounding(pgdb):
    sox = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "daily"}).summary["sections"]["peaks"]["sox"]
    assert (sox["value"], sox["n_same"], sox["at"].strftime("%H:%M")) == (5.0, 48, "00:00")  # 하루 종일 같은 값: 가장 이른 칸과 그 수
    assert "같은 값이 48칸이라 가장 이른 시각을 적었습니다" in full(run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "daily"}))


def test_report_without_prior_data_says_there_is_nothing_to_compare(pgdb):
    text = full(run(pgdb, "report", {"scope": "stack_named", "name": "다라화학 1번", "kind": "weekly"}))
    assert "직전 기간(10-29 ~ 11-04)과 비교하면 NOx는 비교할 자료가 없습니다" in text and "값이 비어 있던 시간은 NOx 144시간, SOx 144시간입니다." in text


def test_josa_and_duration_helpers():
    from app.tools.render import _dur, _ro

    assert [_ro(w) for w in ("굴뚝 1", "굴뚝 3", "굴뚝 10", "가나에너지", "공장", "굴뚝 2번", "서울")] == ["로", "으로", "으로", "로", "으로", "으로", "로"]
    assert [_dur(m) for m in (30, 60, 150, 1440, 0)] == ["30분", "1시간", "2시간 30분", "24시간", "0분"]



def full(r):
    """짧은 요약 + '자세히 보기'(운영 요약 리포트는 섹션 전체가 자세히 보기에 있다)."""
    return render(r) + "\n" + "\n".join(render_details(r))


# ── 내려받기 전 요약(결정 2026-12-01): 결론 1줄 + 확인 3줄 + 받을 내용, 나머지는 '자세히 보기' ──────────────
def test_short_report_is_a_conclusion_three_checks_and_what_you_will_get(pgdb):
    r = run(pgdb, "report", {"scope": "national", "kind": "daily"})
    lines = render(r).split("\n")
    assert len(lines) == 6 and lines[0] == "전국 운영 요약 리포트"
    assert lines[1] == "2026-11-11(수) 하루 전국 굴뚝 5곳: 기준 초과 1곳(가나에너지(주) 굴뚝 1), 정상 값이 없던 곳 2곳(다라화학㈜ 굴뚝 1, 사아정유 굴뚝 1)."
    assert lines[2].startswith("· 수신률") and lines[3].startswith("· 최고값") and lines[4] == "· 값이 가장 오래 빈 곳 다라화학㈜ 굴뚝 1 24시간"
    assert lines[5].startswith("받을 내용: CSV 굴뚝 5곳 × 78열(표에는 값 없는 굴뚝 2곳을 한 줄로) · PDF 2장") and "참고용(법적 효력 없음)" in lines[5] and "약 70분 지연" in lines[5]
    assert "가나에너지(주) 굴뚝 1" in render(r)[:300]  # 직전 대화로 넘어가는 앞 300자 안에 초과 굴뚝 이름이 있다
    details = render_details(r)
    assert any("정상 수신률은 NOx 57.9%, SOx 60.0%" in x for x in details) and "참고용이며 법적 효력이 없습니다." in details


def test_short_report_for_one_stack(pgdb):
    r = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "daily"})
    lines = render(r).split("\n")
    assert lines[1] == "2026-11-11(수) 하루 가나에너지(주) 굴뚝 1: 기준 초과 NOx 2칸(1.0시간), 최고 NOx 60.00 ppm(2026-11-11 12:30)."
    assert "NOx 89.5%(43/48칸)" in lines[2] and "같은 값 48칸" in lines[3] and lines[4] == "· 값이 빈 시간 NOx 2시간 30분"
    assert "CSV 굴뚝 1곳" in lines[5] and "PDF 1장" in lines[5]


def test_pdf_pages_follow_the_layout_rule():
    from app.tools.render import _pdf_pages

    assert [_pdf_pages(n) for n in (1, 3, 4, 10, 11, 40)] == ["1장", "1장", "2장", "2장", "본문 2장 + 부록", "본문 2장 + 부록"]


def test_other_cards_have_no_details(pgdb):
    assert render_details(run(pgdb, "signal", {"scope": "national", "pollutant": "nox", "period": "yesterday"})) == []


# ── 전국 일일 스냅샷(app.report_snapshot): 일일 배치가 만들고 카드가 꺼낸다 ──────────────
SNAPSHOT_SQL = Path(__file__).resolve().parents[3] / "specs" / "d-analytics" / "322-agent-reports" / "contracts" / "report_snapshot.sql"


def test_daily_national_report_is_stored_then_reused_and_full_rows_are_served(pgdb, monkeypatch):
    from datetime import date

    from fastapi.testclient import TestClient

    from app.db import get_conn
    from app.main import app
    from app.tools.report_snapshot import build_and_store, full_rows

    pgdb.conn.execute(SNAPSHOT_SQL.read_text(encoding="utf-8"))
    try:
        first = run(pgdb, "report", {"scope": "national", "kind": "daily"})
        assert first.summary["snapshot"] == {"stored": True} and first.summary["n_rows_full"] == 5
        n = pgdb.query("SELECT count(*) AS n FROM app.report_snapshot")[0]["n"]
        second = run(pgdb, "report", {"scope": "national", "kind": "daily"})  # 두 번째는 저장된 것을 꺼낸다
        assert n == 1 and second.summary["snapshot"] == {"stored": True} and render(second) == render(first)
        assert second.rows[0]["nox_last_ok"].strftime("%H:%M") == "23:30"  # JSON에서 꺼낸 시각이 다시 시각이 된다
        r, stored = build_and_store(pgdb, date(2026, 11, 10), NOW, _dt(2026, 11, 12, 11, 30))  # 배치: 지정한 날
        assert stored and r.status == "ok" and "2026-11-10(화) 하루" in r.meta.period_label
        assert len(full_rows(pgdb, date(2026, 11, 10)).rows) == 5 and full_rows(pgdb, date(2026, 11, 1)) is None
        monkeypatch.setenv("AUTH_DISABLED", "1")
        app.dependency_overrides[get_conn] = lambda: pgdb.conn
        try:
            c = TestClient(app)
            body = c.get("/agent/report/daily", params={"day": "2026-11-10"}).json()
            assert len(body["rows"]) == 5 and body["columns"][0]["label"] == "굴뚝(사업장·번호)"
            assert c.get("/agent/report/daily", params={"day": "2026-11-01"}).status_code == 404
            assert c.get("/agent/report/daily", params={"day": "11월 1일"}).status_code == 422
        finally:
            app.dependency_overrides.clear()
    finally:
        pgdb.conn.execute("DROP TABLE IF EXISTS app.report_snapshot")


def test_daily_national_report_works_without_the_snapshot_table_on_a_non_autocommit_connection(pgdb):
    """마이그레이션 전(표 없음)에도 답한다. 앱 연결은 자동 커밋이 아니어서, 실패한 읽기가 뒤의 조회를 망가뜨리면 안 된다."""
    import psycopg
    from psycopg.rows import dict_row

    from app.tools.core import PsycopgDb
    from tests.conftest import _params

    conn = psycopg.connect(dbname=pgdb.conn.info.dbname, autocommit=False, row_factory=dict_row, **_params())
    try:
        r = run_plan({"card": "report", "args": {"scope": "national", "kind": "daily"}}, Ctx(PsycopgDb(conn), NOW, []))
        assert r.status == "ok" and r.summary["snapshot"] == {"stored": False} and r.summary["sections"]["reception"]["rate"]["nox"] == 57.9
    finally:
        conn.close()


# ── 기간(결정 2026-12-01): 큰 범위는 일일 결과를 합치고, 굴뚝·사업장 하나만 시간대를 조정한다 ──────────────
def _region_scope():
    from app.tools.core import Scope

    return Scope("region", "경기", region="경기")


def _same_numbers(a, b, skip_gaps=False):
    """합친 리포트(a)와 원자료 리포트(b)의 숫자가 같은지(평균은 반올림 차이 0.01까지)."""
    sa, sb = a.summary["sections"], b.summary["sections"]
    assert sa["overview"]["used_slots"] == sb["overview"]["used_slots"] and sa["overview"]["expected_slots"] == sb["overview"]["expected_slots"]
    assert sa["reception"] == sb["reception"] and sa["exceed"] == sb["exceed"] and sa["gaps_top"] == sb["gaps_top"]
    for i in ("nox", "sox"):
        assert (sa["peaks"][i]["value"], sa["peaks"][i]["at"], sa["peaks"][i]["subject"]) == (sb["peaks"][i]["value"], sb["peaks"][i]["at"], sb["peaks"][i]["subject"])
        assert sa["change"]["items"][i] == sb["change"]["items"][i]
    rows_b = {r["stack_key"]: r for r in b.rows}
    for ra in a.rows:
        rb = rows_b[ra["stack_key"]]
        for k, v in ra.items():
            if k.endswith("_mean") and v is not None:
                assert abs(v - rb[k]) <= 0.01, (ra["subject"], k)
            elif k != "subject" and not (skip_gaps and "_gap_" in k and not k.endswith("_gap_min")):  # 여러 날을 합치면 최장 공백은 날짜마다 나눠 센다(근사)
                assert v == rb[k], (ra["subject"], k, v, rb[k])


def test_range_period_whole_days_times_and_limits():
    from app.tools.report_range import RangeError, range_period

    now, as_of = _dt(2026, 11, 12, 11, 40), _dt(2026, 11, 12, 11, 30)
    p = range_period("2026-11-05", "2026-11-11", None, None, now, as_of)
    assert (p.start, p.end, p.slots, p.label) == (_dt(2026, 11, 5), _dt(2026, 11, 12), 336, "2026-11-05 ~ 2026-11-11 (7일)")
    n = range_period("2026-11-11", "2026-11-12", "22:00", "06:00", now, as_of)  # 자정을 넘는 야간
    assert (n.start, n.end, n.slots, n.label) == (_dt(2026, 11, 11, 22), _dt(2026, 11, 12, 6), 16, "2026-11-11 22:00 ~ 2026-11-12 06:00")
    assert range_period("2026-11-12", "2026-11-12", None, None, now, as_of).end == _dt(2026, 11, 12, 12, 0)  # 아직 오지 않은 칸은 자른다
    assert range_period("2026-11-11", "2026-11-11", "09:15", "09:45", now, as_of).start == _dt(2026, 11, 11, 9, 0)  # 30분 칸에 맞춘다(12-07)
    for bad in [("2026-11-11", "2026-11-10", None, None), ("2026-08-01", "2026-11-11", None, None), ("2026-11-11", "2026-11-11", "25:00", None),
                ("2026-11-11", "2026-11-11", "24:00", None), ("2026-11-20", "2026-11-21", None, None), ("11월", "2026-11-11", None, None)]:
        with pytest.raises(RangeError):
            range_period(*bad, now, as_of)


def test_merged_days_equal_one_raw_pass_without_snapshots(pgdb):
    from app.tools.report import period_report
    from app.tools.report_range import merged_report, range_period

    p = range_period("2026-11-10", "2026-11-11", None, None, NOW, _dt(2026, 11, 12, 11, 30))
    merged = merged_report(pgdb, _region_scope(), p, NOW, _dt(2026, 11, 12, 11, 30))
    raw = period_report(pgdb, _region_scope(), p, _dt(2026, 11, 12, 11, 30))
    _same_numbers(merged, raw)
    assert any("원자료로 바로 계산 2일" in n for n in merged.notices)  # 스냅샷 표가 없다


def test_merged_days_equal_one_raw_pass_from_snapshots(pgdb):
    from datetime import date

    from app.tools.report import period_report
    from app.tools.report_range import merged_report, range_period
    from app.tools.report_snapshot import build_and_store

    pgdb.conn.execute(SNAPSHOT_SQL.read_text(encoding="utf-8"))
    try:
        as_of = _dt(2026, 11, 12, 11, 30)
        for d in (date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11)):
            assert build_and_store(pgdb, d, NOW, as_of)[1]
        p = range_period("2026-11-10", "2026-11-11", None, None, NOW, as_of)
        merged = merged_report(pgdb, _region_scope(), p, NOW, as_of)
        assert any("스냅샷 2일)" in n for n in merged.notices)
        _same_numbers(merged, period_report(pgdb, _region_scope(), p, as_of))
        month = merged_report(pgdb, _region_scope(), resolve_period_month(), NOW, as_of)  # 이번 달: 스냅샷 3일 + 나머지·오늘은 원자료
        _same_numbers(month, period_report(pgdb, _region_scope(), resolve_period_month(), as_of), skip_gaps=True)
    finally:
        pgdb.conn.execute("DROP TABLE IF EXISTS app.report_snapshot")


def resolve_period_month():
    from app.tools.core import resolve_period

    return resolve_period("month", NOW, _dt(2026, 11, 12, 11, 30))


def test_old_snapshot_rows_without_slot_counts_fall_back_to_the_gap():
    from app.tools.report_range import _from_row

    acc = {}
    _from_row(acc, {"stack_key": "k", "subject": "굴뚝", "nox_gap_min": 150, "nox_rate": 89.6, "nox_mean": 21.74, "nox_max": 60.0, "nox_exceed": 2, "sox_gap_min": None}, None)
    assert acc["k"]["items"]["nox"]["n_ok"] == 43 and acc["k"]["items"]["sox"]["n_rows"] == 0  # 수신률이 비어 있던 물질은 행이 없던 날


def test_six_weeks_style_national_range_adds_up_the_days(pgdb):
    r = run(pgdb, "report", {"scope": "national", "kind": "range", "date_from": "2026-11-01", "date_to": "2026-11-11"})
    ov = r.summary["sections"]["overview"]
    assert r.status == "ok" and ov["expected_slots"] == 11 * 48 and ov["used_slots"]["nox"] == 192 + 139  # 11-10, 11-11만 자료가 있다
    assert r.summary["sections"]["reception"]["rate"]["nox"] == 12.5 and "2026-11-01 ~ 2026-11-11 (11일)" in r.meta.period_label


def test_specific_date_report_for_big_and_single_scopes(pgdb):
    nat = run(pgdb, "report", {"scope": "national", "kind": "date", "date": "2026-11-10"})
    assert nat.status == "ok" and nat.meta.period_label == "2026-11-10(화) 하루" and nat.summary["sections"]["reception"]["rate"]["nox"] == 80.0
    reg = run(pgdb, "report", {"scope": "region", "region": "경기", "kind": "date", "date": "2026-11-11"})
    assert reg.status == "ok" and reg.summary["sections"]["overview"]["n_stacks"] == 3
    one = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "date", "date": "2026-11-11"})
    assert one.summary["sections"]["reception"]["rate"]["nox"] == 89.6
    for bad in ({"date": "2026-11-12"}, {"date": "2026-11-20"}, {}):
        r = run(pgdb, "report", {"scope": "national", "kind": "date", **bad})
        assert r.status == "error", bad


def test_time_of_day_only_for_one_stack_or_one_site(pgdb):
    night = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "range", "date_from": "2026-11-11", "date_to": "2026-11-12", "time_from": "22:00", "time_to": "06:00"})
    ov = night.summary["sections"]["overview"]
    assert night.status == "ok" and ov["expected_slots"] == 16 and ov["used_slots"] == {"nox": 16, "sox": 16} and "22:00 ~ 2026-11-12 06:00" in night.meta.period_label
    site = run(pgdb, "report", {"scope": "site_named", "name": "가나에너지", "kind": "range", "date_from": "2026-11-11", "date_to": "2026-11-11", "time_from": "09:00", "time_to": "18:00"})
    assert site.status == "ok" and site.summary["sections"]["overview"]["expected_slots"] == 18
    for scope in ({"scope": "national"}, {"scope": "region", "region": "경기"}):
        r = run(pgdb, "report", {**scope, "kind": "range", "date_from": "2026-11-11", "date_to": "2026-11-11", "time_from": "09:00", "time_to": "18:00"})
        assert r.status == "error" and "굴뚝 하나·사업장 하나" in r.notices[0]
    assert run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "daily", "time_from": "09:00"}).status == "error"  # 기간 지정에서만


def test_the_plan_the_screen_builds_for_a_whole_day_range_is_accepted(pgdb):
    """화면은 기간 지정에서 시각 칸 기본값(00:00 ~ 24:00)을 함께 보낸다: 이것은 시간대 조정이 아니라 하루 전체다."""
    r = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "range", "date_from": "2026-11-10", "date_to": "2026-11-11", "time_from": "00:00", "time_to": "24:00"})
    assert r.status == "ok" and r.summary["sections"]["overview"]["expected_slots"] == 96


# ── 근접 칸 · PDF용 시계열 · 내림 표시(서버 보강) ──────────────────────────
def test_near_slots_are_counted_per_stack_and_in_the_sections(pgdb):
    r = run(pgdb, "report", {"scope": "national", "kind": "date", "date": "2026-11-11"})
    near = r.summary["sections"]["near"]
    assert near == {"stacks": 1, "slots": {"nox": 48, "sox": 0}}  # 가나에너지 2번: NOx 하루 종일 92%(90~100%)
    row = next(x for x in r.rows if x["subject"] == "가나에너지(주) 굴뚝 2")
    assert row["nox_n_near"] == 48 and row["nox_exceed"] == 0
    assert [c["key"] for c in r.columns] == [c["key"] for c in __import__("app.tools.report", fromlist=["x"]).period_report_columns()]  # 표·CSV 열은 그대로


def test_series_for_the_top_ten_stacks_with_missing_slots_as_none(pgdb):
    r = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "date", "date": "2026-11-11"})
    series = r.summary["series"]
    assert len(series) == 1 and series[0]["subject"] == "가나에너지(주) 굴뚝 1"
    nox = series[0]["items"]["nox"]
    assert len(nox) == 48 and nox[0]["t"] == _dt(2026, 11, 11, 0, 0)
    by = {p["t"].strftime("%H:%M"): p for p in nox}
    assert by["12:30"] == {"t": _dt(2026, 11, 11, 12, 30), "value": 60.0, "ratio_pct": 120.0, "status": 0}
    assert by["02:30"]["value"] is None and by["02:30"]["status"] == 5  # 점검: 값 없음(0이 아니다)
    assert by["04:30"]["value"] is None and by["04:30"]["status"] is None  # 행 자체가 없는 칸
    nat = run(pgdb, "report", {"scope": "national", "kind": "date", "date": "2026-11-11"})
    assert [s["subject"] for s in nat.summary["series"]] == [x["subject"] for x in nat.rows[:10] if not x.get("no_data")]  # 표와 같은 순서의 상위 10곳(값 없는 굴뚝은 그래프 없음, 12-09)


def test_series_is_left_out_for_periods_longer_than_three_days(pgdb):
    w = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "weekly"})
    assert w.summary.get("series_omitted") is True and "series" not in w.summary
    three = run(pgdb, "report", {"scope": "stack_named", "name": "가나에너지 1번", "kind": "range", "date_from": "2026-11-09", "date_to": "2026-11-11"})
    assert len(three.summary["series"][0]["items"]["nox"]) == 144


def test_rates_are_floored_when_shown():
    from app.tools.render import _fp, _fr

    assert [_fr(x) for x in (89.583, 99.96, 100.0, 57.9166, None)] == ["89.5", "99.9", "100.0", "57.9", "-"]
    assert [_fp(x) for x in (99.6, 117.95, 100.0, None)] == ["99", "117", "100", "-"]


def test_a_site_with_many_stacks_offers_at_most_ten_and_says_how_to_ask(pgdb):
    """12-04 점검: 굴뚝이 많은 사업장(포항 등)은 후보 버튼이 화면을 채웠다 → 지금 비율 높은 순 10개 + 번호로 묻는 법."""
    from app.tools.plan_call import MAX_STACK_OPTIONS, Ctx, run_tool
    from tests.conftest import NOW

    c = pgdb.conn
    a, n = c.execute("SELECT area_nm, fact_manage_nm FROM ref.stack WHERE stack_key LIKE 'S1%%' LIMIT 1").fetchone().values()
    for i in range(3, 43):
        c.execute("INSERT INTO ref.stack (stack_key, area_nm, fact_manage_nm, stack_code, source) VALUES (%s,%s,%s,%s,'site_list') ON CONFLICT DO NOTHING", (f"{a}|{n}|{i}", a, n, str(i)))
    try:
        r = run_tool("value", {"scope": "stack_named", "name": "가나에너지"}, Ctx(pgdb, NOW, []))
        labels = [o["label"] for o in r.needs["options"]]
        assert r.status == "needs_input" and len(labels) == MAX_STACK_OPTIONS
        assert labels[:3] == ["굴뚝 1", "굴뚝 2", "굴뚝 3"]  # 값이 있는 굴뚝 먼저, 나머지는 번호 순
        assert "42개" in r.needs["message"] and "번호로 물어" in r.needs["message"]
    finally:
        c.execute("DELETE FROM ref.stack WHERE stack_key LIKE %s AND stack_code ~ '^[0-9]+$' AND stack_code::int >= 3", (f"{a}|{n}|%",))
