"""운영 기록(2026-12-04 13:42~17:57, 대화 12개·147턴) 분석에서 나온 문제의 회귀 시험. 모델 없이 코드만 본다.

운영 질문을 그대로 두지 않고 시험 자료(합성 사업장 가나에너지·가나화학 등)에 맞춰 바꿨다.
- 끊김·가동중지 top5 → 최댓값 순위로 답함 / 폼이 화면 선택 굴뚝으로 채워짐(7번 되물음)
- 일주일·4일 → 조용히 3일 / '비율' → ppm 순 / 지역 굴뚝 목록 → 사과·엉뚱한 폼
- '포스코' → 13곳 중 하나를 모델이 조용히 고름
- 법령 답 뒤 'select'·'굴뚝 삭제'까지 법령으로(이어지는 질문) / '1~10까지의 굴뚝' → 영상
- 'ㅗ'·'ㅇㅇ' → 검사 피드백·내부 규칙이 답으로 샘
- 찾기→값 조회에서 굴뚝을 고르면 찾기 계획이 다시 실행돼 오류
- 물질·기간을 말하지 않았는데 NOx·어제로 답하고 말하지 않음
"""

from __future__ import annotations

import pytest

from app.chat import CANNOT_TEXT, AskInput, ask
from app.conversation_store import next_state
from app.orch.fixups import assumed_note, fix_calls, week_of
from app.orch.prompts import AGENTS, ROUTE
from app.orch.route import code_route
from app.tools.core import PsycopgDb
from tests.conftest import NOW
from tests.test_orch import OrchBedrock, q, tu


def run(pgdb, bd, message, **kw):
    return ask(AskInput(message=message, sub="test-sub", **kw), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None)


@pytest.fixture()
def orch_on(monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")


# ── 분류: 이어지는 질문은 이어 묻는 말일 때만, 영상은 코드로만 ─────────
@pytest.mark.parametrize(("question", "prev", "want"), [
    ("select", "law", ([], "")),  # 법령 답 뒤의 엉뚱한 말이 법령으로 가지 않는다
    ("굴뚝 삭제", "law", ([], "")),
    ("i want 가나", "law", ([], "")),
    ("가나는?", "data", (["data"], "follow")),
    ("그럼 2번은", "data", (["data"], "follow")),
    ("어떻게 해?", "data", (["law"], "code")),  # 초과 값을 본 뒤 '어떻게 해?'는 조치(법령)
    ("넘으면 처벌 어떻게 받아", None, (["law"], "code")),
    # 조건만 바꾸는 이어 묻기는 직전 분야로(12-04 반례 점검: 좁힌 규칙이 이것까지 Supervisor로 보냈다)
    ("SOx로 바꿔", "data", (["data"], "follow")),
    ("어제로", "data", (["data"], "follow")),
    ("합계로 바꿔", "data", (["data"], "follow")),
    ("오늘 말고 지금 시점으로", "data", (["data"], "follow")),
    ("밤사이", "data", (["data"], "code")),  # 12-05: 밤사이 변화는 데이터 말(overnight)
    ("B는요?", "data", (["data"], "follow")),
    ("gatsox", "data", ([], "")),
    ("https://smokestack-guard.store/", "law", ([], "")),
])
def test_follow_up_only_when_the_question_continues(question, prev, want):
    assert code_route(question, prev) == want


def test_model_route_cannot_choose_video():
    assert "video" not in ROUTE["toolSpec"]["inputSchema"]["json"]["properties"]["d"]["items"]["enum"]


def test_every_agent_but_law_can_say_cannot():
    for name in ("data", "decision", "general"):
        assert "cannot" in [t["toolSpec"]["name"] for t in AGENTS[name][1]]


# ── 질문 대조(fix_calls) ─────────────────────────────────────
@pytest.mark.parametrize(("question", "want"), [
    ("일주일동안 끊긴 굴뚝", ("week", "")),
    ("최근 7일동안", ("week", "")),
    ("최근 4일동안의 ppm", ("week", "4일 단위는 없어 지난 7일(어제까지)로 봤습니다.")),
    ("최근 3일동안", ("h72", "")),
    ("12월 4일 값", (None, "")),  # 날짜의 '4일'은 기간이 아니다
])
def test_period_words(question, want):
    assert week_of(question) == want


def test_gap_top_n_is_reception_rate_not_max_rank_and_not_a_form():
    for call in ({"tool": "rank", "args": {"scope": "national", "top_n": 5, "period": "h72", "measure": "max"}},
                 {"tool": "request_form", "args": {"card": "gaps", "known": {"top_n": 5, "period": "h96"}}}):
        (got,), notes = fix_calls("일주일동안 값이 들어오다 자주 끊긴 굴뚝 top 5를 뽑아줘", [call])
        assert got["tool"] == "reception" and got["args"] == {"view": "rate", "scope": "national", "period": "week"}
        assert notes == ["값이 자주 끊긴 곳은 수신률이 낮은 순으로 봤습니다."]


def test_one_named_stack_gap_question_stays_gaps():
    (got,), _ = fix_calls("가나에너지 1번 굴뚝 빈 구간", [{"tool": "gaps", "args": {"name": "가나에너지 1번 굴뚝"}}])
    assert got["tool"] == "gaps"


@pytest.mark.parametrize(("question", "call", "want"), [
    # 나열은 안 되고 묶어서 준다(2026-12-05): 지역 → 시군구별, '사업장별' → 사업장별, '모든 ○○' → 이름이 맞는 사업장 전부
    ("강원도권에 속해있는 모든 굴뚝 리스트를 뽑아줘", {"tool": "request_form", "args": {"card": "site_view", "known": {"region": "강원도권"}}},
     ("signal", {"group_by": "sigungu", "scope": "region", "region": "강원도"})),
    ("춘천에 있는 굴뚝은 몇개야?", {"tool": "reception", "args": {"scope": "region", "region": "춘천"}}, ("signal", {"group_by": "sigungu", "scope": "region", "region": "춘천"})),
    ("경기도 내에 있는 사업장별 굴뚝을 보여줄 수 있어?", {"tool": "request_form", "args": {"card": "region_compare", "known": {"region": "경기도"}}},
     ("signal", {"group_by": "site", "scope": "region", "region": "경기도"})),
    ("내가 원한건 모든 하이닉스 사업장에 대한 표였어", {"tool": "request_form", "args": {"card": "site_view", "known": {"query": "하이닉스"}}},
     ("signal", {"scope": "sites_named", "name": "하이닉스", "group_by": "site"})),
    ("일주일동안 가동중지가 가장 많이 나온 굴뚝은?", {"tool": "rank", "args": {"scope": "national", "period": "h72", "measure": "max"}},
     ("excluded", {"status": "stopped", "group_by": "stack", "scope": "national", "period": "week"})),
    ("어제 점검 많았던 사업장별로", {"tool": "attention", "args": {"scope": "national"}}, ("excluded", {"status": "inspection", "group_by": "site", "scope": "national"})),
    ("null 값 많은 굴뚝", {"tool": "reception", "args": {"scope": "national"}}, ("excluded", {"status": "null_value", "group_by": "stack", "scope": "national"})),
])
def test_lists_become_grouped_answers(question, call, want):
    (got,), _ = fix_calls(question, [call])
    assert (got["tool"], got["args"]) == want


def test_a_ranking_in_a_region_stays_a_ranking():
    (got,), _ = fix_calls("강원도에서 지금 가장 높은 굴뚝", [{"tool": "rank", "args": {"scope": "region", "region": "강원도", "period": "latest"}}])
    assert got["tool"] == "rank"


def test_ratio_question_ranks_by_ratio():
    (got,), _ = fix_calls("현재 가장 높은 비율이 나오는 굴뚝은?", [{"tool": "rank", "args": {"period": "latest"}}])
    assert got["args"]["metric"] == "ratio"


def test_law_search_gets_the_pollutant_only_for_standard_questions():
    (a,), _ = fix_calls("nox 넘으면 처벌 어떻게 받는지", [{"tool": "search_law", "args": {"query": "처벌", "pollutant": "nox"}}])
    (b,), _ = fix_calls("nox 배출허용기준 얼마야", [{"tool": "search_law", "args": {"query": "배출허용기준", "pollutant": "nox"}}])
    assert "pollutant" not in a["args"] and b["args"]["pollutant"] == "nox"


def test_a_name_the_user_did_not_say_is_cut_back_to_their_words():
    (got,), _ = fix_calls("i want 가나", [{"tool": "stack_summary", "args": {"name": "가나에너지(주)", "scope": "site_named"}}])
    assert got["args"]["name"] == "가나"
    (same,), _ = fix_calls("가나에너지 1번 굴뚝 지금 NOx 값", [{"tool": "value", "args": {"name": "가나에너지(주) 굴뚝 1"}}])
    assert same["args"]["name"] == "가나에너지(주) 굴뚝 1"  # ㈜·굴뚝 표기만 다르면 그대로
    (ctx,), _ = fix_calls("가나 지금 값", [{"tool": "value", "args": {"name": "가나에너지(주) 굴뚝 1"}}], {"[직전 대상] 가나에너지(주) 굴뚝 1"})
    assert ctx["args"]["name"] == "가나에너지(주) 굴뚝 1"  # 맥락에 있던 이름은 지어낸 것이 아니다


def test_assumed_values_are_said_out_loud():
    note = assumed_note("초과한 곳", [{"tool": "attention", "args": {"scope": "national"}}], [])
    assert "물질 NOx" in note and "기간 오늘 현재까지" in note
    assert assumed_note("어제 NOx 초과한 곳", [{"tool": "attention", "args": {"period": "yesterday", "pollutant": "nox"}}], []) == ""
    assert assumed_note("가나에너지 1번 판정", [{"tool": "decision_status", "args": {}}], []) == ""  # 판정은 물질을 비우면 둘 다


def test_the_domain_kept_for_follow_ups_is_the_tool_that_answered():
    st = next_state({}, {"result": {"status": "ok"}, "plan": {"card": "value", "args": {}}, "orch": {"domains": ["law"], "passed": True}}, None)
    assert st["last_domain"] == "data"  # 법령 Agent가 넘기고 일반 Agent가 값으로 답했으면 다음 이어 보기는 데이터


# ── 답 경로(DB) ──────────────────────────────────────────────
def test_input_without_real_letters_does_not_call_the_model(pgdb, orch_on):
    bd = OrchBedrock()
    for text in ("ㅗ", "ㅇㅇ", "ㅂㅈㄷㄱ"):
        out = run(pgdb, bd, text)
        assert out["status"] == "refused" and out["text"] == CANNOT_TEXT["unclear"]
    assert bd.calls == []


def test_cannot_gives_a_fixed_sentence_and_the_nearest_card(pgdb, orch_on):
    bd = OrchBedrock(data=[[tu("cannot", why="unsupported", card="compare")]])
    out = run(pgdb, bd, "굴뚝 값 표에 날짜 열 추가해줘")
    assert out["status"] == "refused" and out["text"] == CANNOT_TEXT["unsupported"]
    assert out["next"] and out["next"]["plan"]["card"] == "compare"


def test_model_text_with_checker_feedback_never_reaches_the_user(pgdb, orch_on):
    leak = "알겠습니다. 지적 감사합니다. 이제부터 지침을 따르겠습니다. request_form을 부르겠습니다."
    bd = OrchBedrock(route=[[tu("route", d=["other"])]], general=[[{"text": leak}], [{"text": leak}]])
    out = run(pgdb, bd, "음 그거 좀")
    assert "지적" not in out["text"] and "request_form" not in out["text"] and out["text"] in CANNOT_TEXT.values()


def test_model_route_video_falls_back_to_general(pgdb, orch_on):
    bd = OrchBedrock(route=[[tu("route", d=["video"])]], general=[[q("rank", top_n=10)]])
    out = run(pgdb, bd, "1~10까지의 굴뚝을 보여줘")
    assert out["orch"]["by"] == "fallback" and out["status"] == "ok"


def test_supervisor_out_ends_with_a_fixed_sentence_without_more_calls(pgdb, orch_on):
    bd = OrchBedrock(route=[[tu("route", d=["out"])]])
    out = run(pgdb, bd, "점심 뭐 먹을지 추천해줘")
    assert [w for w, _ in bd.calls] == ["route"] and out["status"] == "refused" and out["text"] == CANNOT_TEXT["out_of_scope"]
    bd2 = OrchBedrock(route=[[tu("route", d=["out", "data"])]], data=[[q("rank")]])
    assert run(pgdb, bd2, "굴뚝 순위 게임")["orch"]["domains"] == ["data"]  # 다른 분야와 함께면 out은 무시


def test_supervisor_sees_one_line_of_the_previous_turn(pgdb, orch_on):
    bd = OrchBedrock(route=[[tu("route", d=["law"])]], law=[[tu("search_law", query="초과 시 조치")]])
    run(pgdb, bd, "보통 이렇게 넘으면 어떻게 될까", history=[{"q": "이번 달 초과 이력", "tool": "value", "args": {}, "result": "-"}], prev_target=("S2:1", "다라화학㈜ 굴뚝 1"))
    sent = next(kw for w, kw in bd.calls if w == "route")["messages"][0]["content"][0]["text"]
    assert sent.startswith("[직전] 데이터 · ") and "다라화학㈜ 굴뚝 1" in sent and sent.endswith("보통 이렇게 넘으면 어떻게 될까")


def test_picking_a_stack_after_find_then_value_reruns_the_value_plan(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("find", query="가나에너지")], [q("value", name="가나에너지(주)", scope="site_named")]])
    out = run(pgdb, bd, "가나에너지 NOx 수치")
    assert out["status"] == "needs_input" and out["pick"]["plan"]["card"] == "value"  # 12-04 운영: find 계획을 보내 '받지 않는 칸: target'


def test_gap_question_end_to_end_is_reception_with_a_note(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("rank", scope="national", top_n=5, period="h72", measure="max")]])
    out = run(pgdb, bd, "최근 4일동안 값이 들어오다 자주 끊긴 굴뚝 top 5를 뽑아줘")
    assert out["plan"]["card"] == "reception" and out["plan"]["args"]["period"] == "week"
    assert "수신률이 낮은 순으로 봤습니다" in out["text"] and "4일 단위는 없어" in out["text"]


def test_ambiguous_short_name_asks_instead_of_guessing(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("site_view", name="가나에너지(주)", scope="site_named")]])
    out = run(pgdb, bd, "가나 굴뚝들 보여줘")
    assert out["status"] == "needs_input" and len(out["pick"]["options"]) == 2  # 가나에너지·가나화학


# ── 묶어서 답하기(DB, 2026-12-05) ─────────────────────────────
def _tool(pgdb, tool, args):
    from app.tools.plan_call import Ctx, run_tool

    return run_tool(tool, args, Ctx(PsycopgDb(pgdb.conn), NOW))


def test_signal_groups_by_sigungu_and_site(pgdb):
    from app.tools.render import render

    r = _tool(pgdb, "signal", {"scope": "region", "region": "경기도", "group_by": "sigungu"})
    assert r.tool == "signal_groups" and r.status == "ok" and {x["group"] for x in r.rows} >= {"경기도 화성시"}
    assert "묶었습니다" in render(r) and all("n_stacks" in x for x in r.rows)
    s = _tool(pgdb, "signal", {"scope": "national", "group_by": "site"})
    assert {x["group"] for x in s.rows} >= {"가나에너지(주)", "다라화학㈜"} and s.summary["n_stacks"] == sum(x["n_stacks"] for x in s.rows)


def test_sites_named_takes_every_site_matching_the_name(pgdb):
    r = _tool(pgdb, "signal", {"scope": "sites_named", "name": "가나", "group_by": "site"})
    assert r.status == "ok" and "'가나' 사업장 2곳" in r.title  # 가나에너지·가나화학(굴뚝 없는 곳도 범위에는 든다)
    assert _tool(pgdb, "value", {"scope": "sites_named", "name": "가나에너지 1번"}).status in ("ok", "empty", "needs_input")  # 굴뚝 하나 도구는 보통 이름처럼


def test_excluded_by_status_and_null_values(pgdb):
    st = _tool(pgdb, "excluded", {"scope": "national", "status": "inspection", "period": "yesterday"})
    assert st.status == "ok" and st.summary["status"] == "inspection" and set(st.summary["by_reason"]) <= {"점검중"}
    nv = _tool(pgdb, "excluded", {"scope": "national", "status": "null_value", "group_by": "sigungu", "period": "yesterday"})
    assert nv.status == "ok" and "값 없음" in nv.title


def test_stopped_question_end_to_end_is_a_status_count(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("rank", scope="national", period="h72", measure="max")]])
    out = run(pgdb, bd, "일주일동안 가동중지가 가장 많이 나온 굴뚝은?")
    assert out["plan"]["card"] == "excluded" and out["plan"]["args"]["status"] == "stopped" and "가동중지" in out["text"]


def test_region_list_end_to_end_is_grouped(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("request_form", card="site_view", known={"region": "경기도"})]])
    out = run(pgdb, bd, "그럼 경기도의 모든 굴뚝을 알려줘")
    assert out["status"] == "ok" and out["plan"]["card"] == "signal" and "묶었습니다" in out["text"]


# ── 12-05 결정: 표준편차·중앙값, 시간대별 패턴, 자료 첫 수신, 세세한 기간·시각, 시도 묶음·묶음 값, 합계 미지원 ──
def test_median_and_stddev(pgdb):
    from app.tools.render import render

    med = _tool(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번", "period": "yesterday", "measure": "median"})
    sd = _tool(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번", "period": "yesterday", "measure": "stddev"})
    assert med.status == "ok" and med.summary["value"] is not None and "중앙값" in render(med)
    assert sd.status == "ok" and sd.summary["value"] is not None and sd.summary["value"] >= 0 and "표준편차" in render(sd)


def test_hour_pattern_for_one_stack_and_a_region(pgdb):
    from app.tools.render import render

    one = _tool(pgdb, "hour_pattern", {"scope": "stack_named", "name": "가나에너지 1번", "period": "yesterday"})
    assert one.status == "ok" and 20 <= len(one.rows) <= 24 and one.rows[0]["hour"] == "00시" and "가장 높고" in render(one)
    reg = _tool(pgdb, "hour_pattern", {"scope": "region", "region": "경기도", "period": "yesterday"})
    assert reg.status == "ok" and reg.summary["n_stacks"] >= 2 and "합쳐 평균" in render(reg)


def test_first_seen(pgdb):
    from app.tools.render import render

    r = _tool(pgdb, "last_ok", {"scope": "stack_named", "name": "가나에너지 1번", "view": "first"})
    assert r.tool == "first_seen" and r.status == "ok" and r.summary["first_row"] <= r.summary["first_ok"] and "부터 있습니다" in render(r)


def test_detailed_date_and_time_range_only_when_given(pgdb):
    y = (NOW.date() - __import__("datetime").timedelta(days=1)).isoformat()
    r = _tool(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번", "measure": "mean", "date_from": y, "time_from": "00:00", "time_to": "12:00"})
    assert r.status == "ok" and r.meta.period_label.endswith("12:00") and r.summary["n_used"] <= 24
    bad = _tool(pgdb, "value", {"scope": "stack_named", "name": "가나에너지 1번", "date_from": "2026-01-01", "date_to": "2026-06-01"})
    assert bad.status == "error"  # 보고와 같은 상한(92일)


def test_groups_by_sido_carry_mean_and_max_ratio(pgdb):
    r = _tool(pgdb, "signal", {"scope": "national", "group_by": "sido", "period": "yesterday"})
    g = {x["group"]: x for x in r.rows}
    assert "경기도" in g and g["경기도"]["max_ratio"] is not None and g["경기도"]["max_ratio"] >= g["경기도"]["mean_ratio"]


@pytest.mark.parametrize("question", ["가나에너지 1번 굴뚝 어제 NOx 합계", "전국 SOx 총합 알려줘"])
def test_sum_is_not_supported_without_calling_the_model(pgdb, orch_on, question):
    bd = OrchBedrock()
    out = run(pgdb, bd, question)
    assert bd.calls == [] and out["status"] == "refused" and out["text"] == CANNOT_TEXT["sum"]


def test_sum_word_in_a_correction_is_not_blocked(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("value", name="가나에너지 1번", measure="mean", period="yesterday")]])
    out = run(pgdb, bd, "합계 말고 평균으로 가나에너지 1번 굴뚝 어제 값")
    assert out["status"] == "ok"


# ── 정답 붙은 평가 문항 1,375개 점검(2026-12-05)에서 걸린 유형 ──────────────
@pytest.mark.parametrize(("question", "call"), [
    ("점검중이라는 상태가 뭐야?", {"tool": "status_help", "args": {}}),  # 뜻을 묻는 말은 상태 칸 세기가 아니다
    ("측정기기 점검한다고 며칠 꺼두면 처벌받아?", {"tool": "search_law", "args": {"query": "측정기기 점검 가동 중단 처분"}}),
    ("가나에너지 굴뚝 전부 오늘 최댓값 표로", {"tool": "site_view", "args": {"name": "가나에너지", "scope": "site_named", "period": "today", "measure": "max"}}),  # 한 사업장의 굴뚝 전부
])
def test_question_matching_leaves_right_calls_alone(question, call):
    (got,), _ = fix_calls(question, [call])
    assert got["tool"] == call["tool"]


def test_last_week_friday_is_one_day_not_seven():
    assert week_of("지난주 금요일 가나에너지 1번 굴뚝 NOx 평균") == (None, "")
    assert week_of("지난주 같은 요일") == (None, "")
    assert week_of("지난주 NOx 평균") == ("week", "")


@pytest.mark.parametrize(("question", "want"), [
    ("즐겨찾기한 곳 중 오늘 근접한 데", ["data"]),  # '즐겨찾기한'의 '기한'은 법령이 아니다
    ("표준산소농도가 뭐야?", ["law", "data"]),
    ("배출허용기준 초과하면 바로 법 위반이야?", ["law", "data"]),
    ("넌 누구야 이름이 뭐야", []),
    ("가나에너지 1번 허용기준까지 얼마나 남았어", ["data"]),  # 분명한 데이터 말은 Supervisor를 부르지 않는다
    ("가나에너지 1번 어제 그래프로 보여줘", ["data"]),
    ("기준 90% 넘은 곳", ["data"]),
    ("대왕페이퍼 경고가 왜 난 거야?", ["decision"]),
])
def test_code_route_after_the_audit(question, want):
    assert code_route(question, None)[0] == want


# ── Haiku 40문항 측정(12-05) 실패 ─────────────────────────────
def test_hour_pattern_in_a_region_is_not_turned_into_groups():
    (got,), _ = fix_calls("경기도 굴뚝들 시간대별 NOx 평균", [{"tool": "hour_pattern", "args": {"region": "경기도", "scope": "region"}}])
    assert got["tool"] == "hour_pattern"  # 지역 범위 도구 목록을 도구 정의에서 만든다


def test_n_percent_list_is_attention_not_groups():
    (got,), notes = fix_calls("경기도 굴뚝 중 오늘 기준 90% 넘은 곳", [{"tool": "signal", "args": {"region": "경기도", "group_by": "sigungu", "scope": "region"}}])
    assert got["tool"] == "attention" and got["args"]["condition"] == "near" and got["args"]["threshold"] == 90 and "group_by" not in got["args"] and notes
