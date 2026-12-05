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

import json

import pytest

from app.chat import CANNOT_TEXT, AskInput, ask
from app.conversation_store import next_state
from app.orch.fixups import assumed_note, fix_calls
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
    ("합계로 바꿔", "data", (["data"], "code")),  # 12-05: 합계는 데이터 말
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






# ── 정답 붙은 평가 문항 1,375개 점검(2026-12-05)에서 걸린 유형 ──────────────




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




# ── 표 안 질문(12-05): 거르기는 코드가, 직전 표는 도구로 이어받고, 직전 답의 기준은 기록으로 ──
def test_filter_keeps_rows_by_ratio_region_and_no_data(pgdb):
    full = _tool(pgdb, "signal", {"scope": "national", "period": "yesterday"})
    hi = _tool(pgdb, "signal", {"scope": "national", "period": "yesterday", "filter": {"ratio_min": 100}})
    assert all(r["ratio_pct"] >= 100 for r in hi.rows) and len(hi.rows) <= len(full.rows)
    assert hi.summary["n_before_filter"] == len(full.rows) and any("남겼습니다" in n for n in hi.notices)
    gg = _tool(pgdb, "signal", {"scope": "national", "period": "yesterday", "filter": {"region": "경기"}})
    assert gg.rows and all("경기" in r["region"] for r in gg.rows)
    nd = _tool(pgdb, "signal", {"scope": "national", "filter": {"no_data": "exclude"}})
    assert all(r["ratio_pct"] is not None for r in nd.rows)


def test_filter_on_value_rank_uses_the_limit(pgdb):
    r = _tool(pgdb, "rank", {"scope": "national", "period": "yesterday", "top_n": 10, "filter": {"ratio_min": 80}})
    assert r.status == "ok" and all(x["score"] / x["limit_value"] * 100 >= 80 for x in r.rows)


def test_follow_up_filter_end_to_end(pgdb, orch_on):
    hist = [{"q": "어제 NOx 기준 넘거나 가까운 곳", "tool": "signal", "args": {"scope": "national", "period": "yesterday"}, "result": "-"}]
    bd = OrchBedrock(data=[[q("signal", scope="national", period="yesterday", filter={"ratio_min": 100})]])
    out = run(pgdb, bd, "그중 100% 넘는 것만", history=hist)
    assert out["status"] == "ok" and out["plan"]["card"] == "signal" and "남겼습니다" in out["text"]






def test_region_said_with_national_scope_becomes_region_scope():
    (got,), _ = fix_calls("그중 경기도만", [{"tool": "rank", "args": {"scope": "national", "period": "yesterday", "top_n": 10, "region": "경기도"}}])
    assert got["args"]["scope"] == "region" and got["args"]["region"] == "경기도"


@pytest.mark.parametrize("question", ["그중 경기도만", "자료 없음 빼고 보여줘", "이 중 초과한 것만", "거기서 80% 넘는 것만"])
def test_table_follow_ups_are_follow_ups(question):
    assert code_route(question, "data")[1] in ("follow", "code") and code_route(question, "data")[0] == ["data"]


# ── 복잡한 이어받기 측정(12-05) 실패 3건 ────────────────────────
def test_then_trend_for_last_week_runs(pgdb, orch_on):
    hist = [{"q": "어제 초과한 곳", "tool": "attention", "args": {"scope": "national", "period": "yesterday", "condition": "exceed"}, "result": "-"}]
    bd = OrchBedrock(data=[[q("attention", scope="national", condition="exceed", period="yesterday", then={"tool": "trend", "pick": 1, "period": "week"})]])
    out = run(pgdb, bd, "그중 1위 굴뚝 지난 7일 추이", history=hist)
    assert out["status"] == "ok" and any(p and p["tool"] == "trend" and p["args"].get("period") == "week" for p in out["plans"])






# ── 재설계(12-05): 문구 규칙 대신 칸 정합성 + 칸 덮기 + 도구 설명 예시 ──────────────
def test_fixups_never_change_the_tool_from_question_wording():
    # 문구로 도구를 바꾸던 규칙(가동중지→상태 칸, 끊김→수신, 모든 굴뚝→묶음, N%→근접)은 없다. 뜻은 모델이 읽는다
    for q_, call in [("일주일동안 가동중지가 가장 많이 나온 굴뚝은?", {"tool": "rank", "args": {"scope": "national"}}),
                     ("자주 끊긴 굴뚝 top5", {"tool": "rank", "args": {"scope": "national"}}),
                     ("경기도의 모든 굴뚝", {"tool": "rank", "args": {"scope": "region", "region": "경기도"}}),
                     ("기준 90% 넘은 곳", {"tool": "signal", "args": {"scope": "national"}})]:
        (got,), _ = fix_calls(q_, [call])
        assert got["tool"] == call["tool"]


def test_tool_descriptions_carry_the_examples_instead():
    from app.orch.prompts import AGENTS

    rules, tools = AGENTS["data"]
    text = rules + json.dumps(tools, ensure_ascii=False)
    for must in ("status=stopped", "group_by=sido", "sites_named", "ratio_min 100", "region_not", "no_data exclude", "view=first", "초과 횟수 합계는 exceed_history", "최근 4~13일"):
        assert must in text, must


def test_stack_name_with_site_scope_becomes_stack_scope_when_the_tool_takes_it():
    (got,), _ = fix_calls("1위 굴뚝 시간대 패턴", [{"tool": "hour_pattern", "args": {"name": "가나에너지(주) 굴뚝 1", "scope": "site_named"}}])
    assert got["args"]["scope"] == "stack_named"
    (site,), _ = fix_calls("가나에너지 굴뚝들 값", [{"tool": "site_view", "args": {"name": "가나에너지(주)", "scope": "site_named"}}])
    assert site["args"]["scope"] == "site_named"


@pytest.mark.parametrize(("question", "call", "want"), [
    ("그중 경기도만", {"tool": "rank", "args": {"scope": "national"}}, "지역 '경기"),
    ("경기도 빼고 나머지만", {"tool": "attention", "args": {"scope": "national", "filter": {"region": "경기도"}}}, "빼라고"),
    ("SOx로", {"tool": "attention", "args": {"scope": "national"}}, "SOx"),
    ("80% 넘는 것만", {"tool": "signal", "args": {"scope": "national"}}, "80%"),
    ("5곳만 보여줘", {"tool": "rank", "args": {"scope": "national", "top_n": 10}}, "5곳"),
    ("오늘 9시부터 11시까지 평균", {"tool": "value", "args": {"name": "가나에너지 1번", "scope": "stack_named"}}, "9시부터"),
    ("어제 가동중지 많은 굴뚝", {"tool": "rank", "args": {"scope": "national"}}, "가동중지"),
])
def test_coverage_flags_known_words_missing_from_the_call(pgdb, question, call, want):
    from app.orch import coverage

    miss = coverage.missing(question, [call], PsycopgDb(pgdb.conn))
    assert miss and any(want in m for m in miss)


@pytest.mark.parametrize(("question", "call"), [
    ("그중 경기도만", {"tool": "rank", "args": {"scope": "region", "region": "경기도"}}),
    ("경기도 빼고 나머지만", {"tool": "attention", "args": {"scope": "national", "filter": {"region_not": "경기"}}}),
    ("가나에너지 1번 굴뚝 SOx 판정", {"tool": "decision_status", "args": {"name": "가나에너지 1번", "scope": "stack_named"}}),  # 물질을 비우면 둘 다
    ("점검중이라는 상태가 뭐야?", {"tool": "status_help", "args": {}}),  # 정의 질문은 검사하지 않는다
    ("80% 넘는 것만", {"tool": "signal", "args": {"scope": "national", "filter": {"ratio_min": 80}}}),
    ("오늘 9시부터 11시까지 평균", {"tool": "value", "args": {"name": "가나에너지 1번", "scope": "stack_named", "time_from": "09:00", "time_to": "11:00"}}),
])
def test_coverage_passes_when_the_call_covers_the_words(pgdb, question, call):
    from app.orch import coverage

    assert coverage.missing(question, [call], PsycopgDb(pgdb.conn)) == []


def test_invented_filter_region_is_dropped(pgdb):
    from app.orch import coverage

    (c,) = coverage.clean_filters([{"tool": "attention", "args": {"filter": {"region": "exclude_gyeonggi", "ratio_min": 90}}}], PsycopgDb(pgdb.conn))
    assert c["args"]["filter"] == {"ratio_min": 90}


def test_region_not_filter_excludes(pgdb):
    r = _tool(pgdb, "signal", {"scope": "national", "period": "yesterday", "filter": {"region_not": "경기"}})
    assert r.rows and all("경기" not in x["region"] for x in r.rows)


def test_model_fixes_the_call_after_the_coverage_feedback_once(pgdb, orch_on):
    hist = [{"q": "어제 NOx 높은 곳", "tool": "rank", "args": {"scope": "national", "period": "yesterday", "top_n": 10}, "result": "-"}]
    bd = OrchBedrock(data=[[q("rank", scope="national", period="yesterday", top_n=10)],
                           [q("rank", scope="region", region="경기도", period="yesterday", top_n=10)]])
    out = run(pgdb, bd, "그중 경기도만", history=hist)
    assert out["status"] == "ok" and out["plan"]["args"]["scope"] == "region" and any(s["stage"] == "칸 덮기" for s in out["trace"]["steps"])
    assert [w for w, _ in bd.calls].count("data") == 2  # 다시 고르기는 1회


def test_coverage_retry_does_not_apologize_when_the_model_keeps_its_call(pgdb, orch_on):
    same = [q("rank", scope="national", period="yesterday", top_n=10)]
    bd = OrchBedrock(data=[same, same])
    out = run(pgdb, bd, "어제 SOx 말고 NOx 높은 곳")  # 'SOx'가 칸에 없지만 일부러 뺀 것: 같은 호출이면 그대로 실행
    assert out["status"] == "ok" and out["plan"]["card"] == "rank"


# ── 로컬 다리 다턴 시험(12-05)에서 나온 7건 ─────────────────────────
def test_card_only_tools_and_stack_scope_leave_the_right_target(pgdb):
    from app import targets
    from app.main import _want_of

    assert _want_of("compare") == "stack" and _want_of("device_suspect") == "stack"
    ev = {"plan": {"card": "decision_status", "args": {"scope": "stack_named", "name": "가나에너지 1번"}}, "result": {"status": "empty"}}
    t = targets.turn_target(PsycopgDb(pgdb.conn), ev, _want_of("decision_status"))
    assert t and ":" in t["id"] and "굴뚝 1" in t["label"]  # 사업장이 아니라 굴뚝


def test_name_with_bare_gulttuk_resolves(pgdb):
    r = _tool(pgdb, "last_ok", {"scope": "stack_named", "name": "다라화학 굴뚝", "view": "first"})
    assert r.status in ("ok", "empty") and "찾지 못했습니다" not in " ".join(r.notices)


def test_missing_value_is_not_shown_as_zero():
    from app.conversation_store import _num

    assert _num({"label": "A", "value": None, "n_used": 0}) is None and _num({"value": 3.0}) == 3.0




def test_empty_result_is_final_without_asking_the_model_again(pgdb, orch_on):
    bd = OrchBedrock(data=[[q("value", name="사아정유 1번", scope="stack_named", period="yesterday")]])
    out = run(pgdb, bd, "사아정유 1번 어제 NOx 값")
    assert out["status"] == "ok" and [w for w, _ in bd.calls].count("data") == 1


# ── 질문 문구 정규식 점검(12-05): 답을 틀리게 만들던 것 ─────────────────
@pytest.mark.parametrize(("text", "want"), [("안녕", "SMALLTALK"), ("고마워요!", "SMALLTALK"), ("하이 반가워요 모키", "SMALLTALK"),
                                            ("안녕 가나에너지 상태", "ALLOW"), ("하이 포항 공장 어때", "ALLOW"), ("감사합니다 그럼 SOx는?", "ALLOW")])
def test_greeting_only_when_the_whole_message_is_courtesy(text, want):
    from app.guard import check_input

    assert check_input(text).action == want


def test_whole_status_plan_only_for_the_bare_phrase():
    from app.orch.route import fixed_plan

    assert fixed_plan("지금 괜찮아?") and fixed_plan("다들 괜찮아요?")
    assert fixed_plan("지금 괜찮아? 가나에너지 1번 굴뚝은") is None


def test_period_chosen_by_the_model_is_kept():
    for q_ in ("지난주 월~수 평균", "지난 7일 중 어제만", "최근 5일 중 가장 높은 날"):
        (got,), _ = fix_calls(q_, [{"tool": "value", "args": {"name": "가나에너지 1번", "scope": "stack_named", "period": "yesterday"}}])
        assert got["args"]["period"] == "yesterday"
    (bad,), _ = fix_calls("최근 4일", [{"tool": "value", "args": {"name": "가나에너지 1번", "scope": "stack_named", "period": "h96"}}])
    assert "period" not in bad["args"]  # 허용 값이 아닌 기간만 버린다


def test_basis_text_for_compare():
    from app.orch.fixups import basis_text

    t = basis_text([{"tool": "compare", "args": {"compare_by": "period", "period_a": "yesterday", "period_b": "today"}, "result": ""}])
    assert "물질 NOx" in t and "어제 하루 대 오늘" in t


@pytest.mark.parametrize("question", ["이거 NOx야 SOx야?", "기간이 어떻게 돼?", "몇 시 기준 자료예요?"])
def test_basis_question_any_wording_via_the_model_tool(pgdb, orch_on, question):
    hist = [{"q": "최근 3일 NOx 높은 곳 10개", "tool": "rank", "args": {"scope": "national", "period": "h72", "top_n": 10}, "result": "전국 NOx 최댓값 높은 순서 · 2026-11-12 11:30 측정분 기준입니다."}]
    bd = OrchBedrock(route=[[tu("route", d=["data"])]], data=[[tu("last_basis")]])  # 분야 말이 없으면 Supervisor가 고른다
    out = run(pgdb, bd, question, history=hist)
    assert out["status"] == "ok" and "직전 답의 기준은 물질 NOx · 기간 최근 3일" in out["text"]


def test_basis_and_new_request_together(pgdb, orch_on):
    hist = [{"q": "어제 NOx 높은 곳", "tool": "rank", "args": {"scope": "national", "period": "yesterday", "top_n": 10}, "result": "-"}]
    bd = OrchBedrock(data=[[tu("last_basis"), q("rank", scope="national", period="yesterday", top_n=10, pollutant="sox")]])
    out = run(pgdb, bd, "이게 언제 기준이야? 그리고 SOx로도 보여줘", history=hist)
    assert out["status"] == "ok" and out["text"].startswith("직전 답의 기준은") and "SOx" in out["text"]


def test_sum_is_the_models_cannot_and_count_sums_pass(pgdb, orch_on):
    bd = OrchBedrock(data=[[tu("cannot", why="sum")]])
    out = run(pgdb, bd, "가나에너지 1번 어제 NOx 합계")
    assert out["status"] == "refused" and out["text"] == CANNOT_TEXT["sum"]
    bd2 = OrchBedrock(data=[[q("exceed_history", scope="national", period="month")]])
    assert run(pgdb, bd2, "이번 달 초과 횟수 합계")["status"] == "ok"  # 횟수 합은 막지 않는다


# ── Haiku 다턴 측정(12-05) ─────────────────────────────────────
def test_a_bare_trailing_number_is_the_stack_code_only_when_the_whole_name_is_no_site(pgdb):
    """Haiku는 '가나에너지 1'처럼 번·굴뚝 없이 번호를 붙인다. 이름 전체로 못 찾을 때만 끝 숫자를 굴뚝 번호로 본다."""
    from app.tools.plan_call import Ctx, resolve_scope

    ctx = Ctx(PsycopgDb(pgdb.conn), NOW, [])
    for name in ("가나에너지 1", "가나에너지(주) 1"):
        sc = resolve_scope(ctx, {"scope": "stack_named", "name": name}, "value", want="stack")
        assert getattr(sc, "stack_key", None), (name, sc)
    miss = resolve_scope(ctx, {"scope": "stack_named", "name": "없는회사 1"}, "value", want="stack")
    assert miss.status == "error"


def test_a_form_for_a_named_target_runs_the_tool_unless_it_is_card_only():
    (got,), _ = fix_calls("가나에너지 2번 굴뚝으로", [{"tool": "request_form", "args": {"card": "value", "known": {"name": "가나에너지 2번 굴뚝"}, "missing": []}}])
    assert got["tool"] == "value" and got["args"] == {"name": "가나에너지 2번 굴뚝", "scope": "stack_named"}
    (form,), _ = fix_calls("가나에너지 1번 어제랑 비교", [{"tool": "request_form", "args": {"card": "compare", "known": {"name": "가나에너지 1번"}, "missing": []}}])
    assert form["tool"] == "request_form"
    (noname,), _ = fix_calls("값 보여줘", [{"tool": "request_form", "args": {"card": "value", "known": {}, "missing": []}}])
    assert noname["tool"] == "request_form"
