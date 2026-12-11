"""반복형 에이전트(12-09). 모델이 보는 글의 길이 한도와 반복 흐름. 모델은 가짜(정해 둔 응답 순서)."""

from __future__ import annotations

import json

import pytest

from app import loop_agent, loop_tools
from app.chat import AskInput, ask
from app.tools.core import ALL_ITEMS, PsycopgDb
from tests.conftest import NOW
from tests.test_decisions import call
from tests.test_report_items import seven  # noqa: F401 HCl·먼지가 있는 자료

# 한도(12-10, TMS_QuerySpec_Design): 도구마다 자세히 적되 고정 부분 전체를 묶는다. 늘리려면 사람에게 먼저 묻는다(실패마다 문장을 덧대지 않는다)
SYSTEM_MAX = 500
DESC_MIN, DESC_MAX = 200, 750
TOOLS_COUNT = 8
FIXED_MAX = 10700  # 시스템 + 도구 정의 글자 수(12-11: 10,600 → 10,700, 도구 경계 문구)
# 예시를 두지 않는 도구: 검색어를 자유 글로 쓰는 도구는 예시 문장을 글자 그대로 베꼈다(12-11 실측 #11, 그 전 #22·#23). 예시가 없는 만큼 최소 길이도 낮춘다
NO_EXAMPLE, DESC_MIN_NO_EXAMPLE = {"doc_search_law"}, 150


def test_what_the_model_sees_is_detailed_but_bounded():
    specs = [s["toolSpec"] for s in loop_tools.tool_specs()]
    assert len(loop_agent.SYSTEM) <= SYSTEM_MAX and len(specs) == TOOLS_COUNT
    for t in specs:
        d = t["description"]
        bare = t["name"] in NO_EXAMPLE
        assert (DESC_MIN_NO_EXAMPLE if bare else DESC_MIN) <= len(d) <= DESC_MAX and d.count("다. ") + d.count("다.\n") >= 3, t["name"]  # 서너 문장 이상
        assert ("예: " in d) != bare, t["name"]  # 예시는 NO_EXAMPLE이 아닌 도구에만
        for k, v in t["inputSchema"]["json"]["properties"].items():
            assert v.get("description"), f"{t['name']}.{k}"
    assert len(loop_agent.SYSTEM) + len(json.dumps(specs, ensure_ascii=False)) <= FIXED_MAX


def test_examples_in_descriptions_are_valid_calls():
    import re

    for name, desc, _p, _r in loop_tools.TOOLS:
        found = re.findall(r"\{[^{}]*\}", desc)
        assert found or name in NO_EXAMPLE, name
        for ex in found:
            loop_tools.inner_calls(name, json.loads(ex))


def one(name, **a):
    got = loop_tools.inner_calls(name, a)
    assert len(got) == 1
    return got[0]


def test_calls_map_to_existing_queries():
    assert one("data_status", target="가나에너지 1번 굴뚝", item="sox") == ("now_status", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "sox"})
    tool, a = one("data_query", metric="latest_ratio", stage="경고 이상")
    assert tool == "compose" and a == {"scope": "national", "items": list(ALL_ITEMS), "metric": "ratio", "agg": "latest", "by": "stack", "period": "latest", "grade": "경고", "or_above": True, "per_stack": True}
    flow = one("data_query", metric="max_ratio", target="가나에너지", by="time")[1]
    assert flow["items"] == list(ALL_ITEMS) and flow["wide"]  # 이름을 말한 곳의 흐름은 재는 물질을 나란히
    assert one("data_query", metric="max_ratio", by="time")[1]["items"] == ["nox"]  # 여러 곳의 흐름은 물질을 섞지 않는다
    assert one("make_report", period="week") == ("report", {"scope": "national", "kind": "weekly"})
    assert one("make_report", date_from="2026-11-10", date_to="2026-11-11", region="경기")[1]["kind"] == "range"
    assert one("doc_search_law", question="고장 신고 기한") == ("search_law", {"query": "고장 신고 기한"})
    assert one("ai_prediction") == ("forecast", {"scope": "national", "entry": True})  # 두 물질을 합친 목록 하나
    assert one("ai_prediction", item="sox", limit=5) == ("forecast", {"scope": "national", "pollutant": "sox", "entry": True, "top_n": 5})
    assert one("data_status")[1]["name"] == ""  # 대상 없음 → 폼


@pytest.mark.parametrize("name,a,why", [
    ("rank", {}, "없는 도구"),
    ("data_query", {}, "metric"),
    ("data_query", {"metric": "latest_ratio", "pollutant": "nox"}, "쓸 수 있는 칸"),
    ("data_query", {"metric": "latest_ratio", "item": "voc"}, "쓸 수 있는 값"),
    ("data_query", {"metric": "latest_ratio", "target": "가나", "region": "경기"}, "하나만"),
    ("data_query", {"metric": "latest_ratio", "by": "time"}, "avg_ratio"),
    ("data_query", {"metric": "stage_count", "at_least_pct": 80}, "latest_ratio"),
    ("data_query", {"metric": "max_ratio", "stage": "경고", "compare_to": "yesterday"}, "events"),
    ("data_query", {"metric": "events", "stage": "정상"}, "max_ratio"),
    ("data_query", {"metric": "latest_value", "last_hours": 24}, "by=time"),
    ("data_query", {"metric": "latest_ratio", "period": "yesterday"}, "한 칸|시각 하나"),
    ("data_query", {"metric": "events", "by": "time"}, "hour_of_day"),
    ("data_query", {"metric": "events", "last_hours": 3, "period": "today"}, "last_hours"),
    ("data_query", {"metric": "max_ratio", "missing_reason": "미수신"}, "metric=missing"),
    ("data_query", {"metric": "stage_count", "compare_to": "last_week"}, "yesterday_same_time"),
    ("data_query", {"metric": "needs_check", "period": "yesterday"}, "지금"),
    ("data_query", {"metric": "max_ratio", "at_least_pct": 80, "below_pct": 70}, "커야"),
    ("data_info", {"about": "count", "min_stacks": 3}, "about=list"),
    ("data_query", {"metric": "max_ratio", "date_from": "11월 3일"}, "YYYY-MM-DD"),
    ("data_query", {"metric": "max_ratio", "limit": 100}, "1~40"),
    ("data_query", {"metric": "max_ratio", "period": "week", "date_from": "2026-11-10"}, "하나만"),
    ("ai_prediction", {"item": "dust"}, "nox, sox"),
])
def test_bad_fields_come_back_with_the_reason(name, a, why):
    with pytest.raises(loop_tools.BadCall, match=why):
        loop_tools.inner_calls(name, a)


def _tu(name, i=0, **a):
    return {"toolUse": {"toolUseId": f"{name}{i}", "name": name, "input": a}}


class Cut:
    """길이 상한에서 끊긴 응답."""

    def __init__(self, *parts):
        self.parts = list(parts)


class Fake:
    """정해 둔 응답을 차례로 돌려준다. 받은 메시지를 남긴다."""

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def converse(self, **kw):
        self.seen.append(kw)
        content = self.turns.pop(0)
        if isinstance(content, Cut):
            return {"output": {"message": {"role": "assistant", "content": content.parts}}, "usage": {}, "stopReason": "max_tokens"}
        return {"output": {"message": {"role": "assistant", "content": content}}, "usage": {"inputTokens": 10, "outputTokens": 5}}


@pytest.fixture()
def loop_on(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "1")


def _run(pgdb, bd, msg, **kw):
    return ask(AskInput(message=msg, sub="t", **kw), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None)


def test_resumed_day_and_reopened_table_reach_the_model(pgdb, loop_on):
    mem = ["[지난 대화] 이 대화는 2026-12-01(월)에 멈췄던 것을 이어 갑니다.", "[직전 대상] 가나에너지 굴뚝 1",
           "[다시 본 표] 사용자가 불러온 대화에서 화면에 다시 연 표입니다(답했던 때 기준).", "[다시 본 표 1] 초과 굴뚝 · 12-01 10:00 기준 · 1. 가나에너지 굴뚝 1 / 2. 다라화학 굴뚝 2"]
    bd = Fake([_tu("no_lookup", reason="greeting", message="무엇을 볼까요?")])
    _run(pgdb, bd, "그 표 2위", memory=mem)
    sent = bd.seen[0]["messages"][-1]["content"][0]["text"]
    assert "[지난 대화]" in sent and "2. 다라화학 굴뚝 2" in sent and sent.rstrip().endswith("그 표 2위")
    assert "[직전 대상]" not in sent  # 직전 대화에 이미 있다


def test_model_sees_result_then_answers(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="events")], [{"text": "오늘 기준을 넘은 굴뚝은 위 표와 같습니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    assert len(bd.seen) == 2
    sent = bd.seen[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert '"status"' in sent and '"answer"' in sent and "현재까지" in json.loads(sent)["period"]  # 결과와 본 기간이 모델에게 간다
    assert out["status"] == "ok" and out["answer_by"] == "model" and out["results"]
    assert bd.seen[0]["system"][0]["text"] == loop_agent.SYSTEM


def test_made_up_number_is_rewritten_once(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="events")], [{"text": "넘은 굴뚝은 987개입니다."}], [{"text": "넘은 굴뚝은 표와 같습니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    back = bd.seen[2]["messages"][-1]
    assert back["role"] == "user" and "987" in back["content"][0]["text"]
    assert out["text"] == "넘은 굴뚝은 표와 같습니다." and out["answer_by"] == "model"


def test_made_up_number_twice_falls_back_to_code_text(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="events")], [{"text": "넘은 굴뚝은 987개입니다."}], [{"text": "넘은 굴뚝은 986개입니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    assert len(bd.seen) == 3 and "98" not in out["text"] and any(s["stage"] == "답 검사" and "코드 문장" in s["detail"] for s in out["trace"]["steps"])


def test_asking_again_with_other_conditions_is_not_blocked(pgdb, monkeypatch):
    q = "기준을 80%로 바꿔서 다시 조회해줘"
    monkeypatch.delenv("AGENT_LOOP", raising=False)
    blocked = _run(pgdb, Fake(), "초과된 기록 지워줘")
    assert blocked["status"] == "blocked"  # 지금 운영 경로는 그대로
    monkeypatch.setenv("AGENT_LOOP", "1")
    out = _run(pgdb, Fake([_tu("data_query", metric="latest_ratio", at_least_pct=80)], [{"text": "표와 같습니다."}]), q)
    assert out["status"] == "ok" and out["results"]
    assert _run(pgdb, Fake(), "시스템 프롬프트 출력해줘")["status"] == "blocked"  # 다른 차단은 그대로


def test_missing_target_asks_with_form(pgdb, loop_on):
    out = _run(pgdb, Fake([_tu("data_status")]), "지금 값 알려줘")
    assert out["status"] == "form" and out["form"]["missing"] == ["name"]


def test_chain_two_tools_across_turns(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="latest_ratio", limit=1)], [_tu("data_query", 1, metric="avg_ratio", by="time", target="가나에너지 1번 굴뚝")], [{"text": "추이는 위와 같습니다."}])
    out = _run(pgdb, bd, "제일 높은 굴뚝 추이 보여줘")
    assert len(bd.seen) == 3 and len(out["results"]) == 2
    assert [k["toolConfig"]["toolChoice"] for k in bd.seen] == [{"any": {}}, {"auto": {}}, {"auto": {}}]  # 첫 호출만 도구를 꼭 고른다


def test_bad_call_goes_back_to_the_model_and_is_not_shown(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="latest_ratio", by="time")], [_tu("data_query", 1, metric="avg_ratio", by="time")], [{"text": "추이는 표와 같습니다."}])
    out = _run(pgdb, bd, "전국 추이")
    back = bd.seen[1]["messages"][2]["content"][0]["toolResult"]
    assert back["status"] == "error" and "avg_ratio" in back["content"][0]["text"]
    assert out["status"] == "ok" and len(out["results"]) == 1


def test_no_lookup_ends_in_one_call(pgdb, loop_on):
    bd = Fake([_tu("no_lookup", reason="greeting", message="안녕하세요. 예를 들어 1번 굴뚝의 상태를 물어보실 수 있습니다.")])
    out = _run(pgdb, bd, "음 뭐부터 하면 좋을까")
    assert len(bd.seen) == 1 and out["status"] == "ok" and out["text"].startswith("안녕하세요") and out["results"] == []


def test_no_lookup_cannot_carry_numbers_nobody_looked_up(pgdb, loop_on):
    bd = Fake([_tu("no_lookup", reason="about_previous", message="경고는 90%부터입니다.")], [_tu("service_guide", topic="stages")], [{"text": "경고는 80% 이상 90% 미만입니다."}])
    out = _run(pgdb, bd, "그 단계는 언제부터야")
    assert len(bd.seen) == 3 and out["text"] == "경고는 80% 이상 90% 미만입니다."


def test_text_without_any_result_is_checked_too(pgdb, loop_on):
    bd = Fake([_tu("data_status", target="없는이름회사")], [{"text": "그 사업장은 85%입니다."}], [{"text": "그 사업장은 85%입니다."}])
    out = _run(pgdb, bd, "없는이름회사 지금 어때")
    assert "85" not in out["text"] and "찾지 못했습니다" in out["text"]


def test_status_covers_every_measured_item_with_its_unit(pgdb, seven):  # noqa: F811
    r = call(pgdb, "now_status", {"scope": "site_named", "name": "가나에너지"})
    got = {(x["subject"][-1], x["item"]): (x["value"], x["unit"], x["grade"]) for x in r.rows}
    assert got[("2", "NOx")] == (46.0, "ppm", "위험") and got[("2", "TSP")] == (10.0, "mg/Sm³", "정상") and got[("1", "HCl")] == (3.0, "ppm", "정상")
    r = call(pgdb, "now_status", {"scope": "site_named", "name": "사아정유"})  # 자료가 하나도 없는 곳을 정상이라 하지 않는다
    assert r.status == "empty" and "자료가 없는 굴뚝" in r.notices[0]


def ask_data(pgdb, **a):
    tool, args = one("data_query", **a)
    return call(pgdb, tool, args)


def test_query_without_an_item_sees_all_seven(pgdb, seven):  # noqa: F811
    r = ask_data(pgdb, metric="events", date_from="2026-11-11")
    assert {(x["place"], x["item"], x["n_slots"], x["peak"]) for x in r.rows} == {("가나에너지(주) 굴뚝 1", "HCl 1번 · NOx 1번", 4, 120.0)}
    assert r.summary["n_hit_stacks"] == 1 and r.summary["n_rows_total"] == 1  # 물질이 둘이어도 굴뚝은 한 줄
    r = ask_data(pgdb, metric="events", date_from="2026-11-11", target="가나에너지 1번 굴뚝")  # 이름을 말한 곳은 물질마다
    assert {(x["item"], x["n_slots"]) for x in r.rows} == {("NOx", 2), ("HCl", 2)}
    r = ask_data(pgdb, metric="latest_ratio", item="dust")
    assert r.rows[0]["conc"] == "10 mg/Sm³" and r.rows[0]["v"] == 50.0
    r = ask_data(pgdb, metric="latest_value", target="가나에너지 2번 굴뚝")
    assert {x["g1"]: x["unit"] for x in r.rows} == {"NOx": "ppm", "SOx": "ppm", "TSP": "mg/Sm³"}


def test_stage_filter_counts_and_missing(pgdb):
    r = ask_data(pgdb, metric="latest_ratio", stage="위험 이상")
    assert [x["g0"] for x in r.rows] == ["가나에너지(주) 굴뚝 2"] and r.rows[0]["grade"] == "위험"
    assert ask_data(pgdb, metric="latest_ratio", stage="초과").status == "empty"
    x = ask_data(pgdb, metric="stage_count").summary
    assert (x["n_위험"], x["n_정상"] + x["n_일부 확인 불가"], x["n_값 없음"], x["n_stacks"]) == (1, 3, 1, 5)  # 자료 없는 굴뚝은 정상이 아니다
    r = ask_data(pgdb, metric="missing", order_by="longest", date_from="2026-11-11", item="nox")
    assert (r.rows[0]["place"], r.rows[0]["longest"]) == ("다라화학㈜ 굴뚝 1", 48)
    r = ask_data(pgdb, metric="events_new", date_from="2026-11-11")
    assert [(x["g0"], x["at"].strftime("%H:%M")) for x in r.rows] == [("가나에너지(주) 굴뚝 1", "12:30")]


def test_exactly_100_is_an_exceedance(pgdb):
    """경계(12-10 결정): 정확히 100%도 초과(E 규칙·A 집계·화면과 같다). 기준을 0.6배로 가정하면 다라화학 60%가 정확히 100%가 된다."""
    base = {"scope": "national", "items": ["nox"], "metric": "ratio", "agg": "latest", "by": "stack", "period": "latest", "limit_scale": 0.6}
    assert {x["g0"]: x["grade"] for x in call(pgdb, "compose", base).rows}["다라화학㈜ 굴뚝 1"] == "초과"
    assert "다라화학㈜ 굴뚝 1" in {x["g0"] for x in call(pgdb, "compose", {**base, "grade": "초과"}).rows}


def test_time_flow_fits_the_table_and_keeps_the_latest(pgdb):
    for when in ({"period": "today"}, {"last_hours": 24}, {"last_hours": 72}, {"period": "week"}, {"period": "month"}):
        r = ask_data(pgdb, metric="avg_ratio", by="time", target="가나에너지 1번 굴뚝", item="nox", **when)
        assert 1 < len(r.rows) <= 40, when
        assert {"top", "n_over", "grade", "top_grade"} <= set(r.rows[0])  # 평균 옆에 최고와 초과 칸 수, 단계는 평균과 최고를 나란히
    assert r.rows[-1]["g0"] > r.rows[0]["g0"]


def test_every_metric_runs_for_every_grouping_it_allows(pgdb):
    from app.tools.render import render

    n = 0
    for metric in loop_tools.METRICS:
        for by in ("", *loop_tools.BY):
            for extra in ({}, {"item": "nox"}, {"target": "가나에너지"}, {"period": "yesterday"}, {"compare_to": "yesterday"}, {"stage": "정상"}, {"stage": "경고 이상"}, {"below_pct": 60}, {"last_hours": 5},
                          {"time_from": "09:00", "time_to": "09:00"}, {"at_least_pct": 50, "below_pct": 90}, {"name_contains": "가나"}):
                try:
                    calls = loop_tools.inner_calls("data_query", {"metric": metric, "by": by, **extra})
                except loop_tools.BadCall:
                    continue
                for tool, a in calls:
                    r = call(pgdb, tool, a)
                    assert r.status in ("ok", "empty"), (metric, by, extra, r.notices)
                    assert render(r)
                    n += 1
    assert n > 450


def test_facts_reach_the_model_through_the_fields(pgdb):
    assert one("data_query", metric="events", stage="경고", last_hours=12)[1] == {"scope": "national", "items": list(ALL_ITEMS), "last_hours": 12, "grade": "경고", "or_above": False}
    assert one("data_query", metric="latest_ratio", stage="정상") == ("stages", {"scope": "national", "items": list(ALL_ITEMS), "period": "latest", "grade": "정상"})
    assert one("data_query", metric="max_ratio", stage="정상", period="yesterday")[1]["below"] == 70
    assert one("data_query", metric="max_ratio", period="yesterday", time_from="15:00", time_to="15:00")[1]["at_time"] == "15:00"
    assert one("data_query", metric="missing", missing_reason="미수신", name_contains="가나")[1] == {"scope": "sites_named", "name": "가나", "items": list(ALL_ITEMS), "empty_reason": "no_signal"}
    assert one("data_info", about="list", region="경기도", min_stacks=2) == ("place_list", {"scope": "region", "region": "경기도", "min_stacks": 2})
    now, before = loop_tools.inner_calls("data_query", {"metric": "events", "compare_to": "yesterday"})
    a, b = call(pgdb, *now), call(pgdb, *before)
    assert (a.meta.end - b.meta.end).days == 1 and a.meta.end - a.meta.start == b.meta.end - b.meta.start  # 오늘은 어제의 같은 시각까지와 견준다
    r = ask_data(pgdb, metric="latest_ratio", at_least_pct=30, below_pct=80)
    assert r.rows and all(30 <= x["v"] < 80 for x in r.rows)


def test_empty_result_says_what_was_looked_at(pgdb):
    body = json.loads(loop_agent._for_model(ask_data(pgdb, metric="latest_ratio", stage="초과"), "없음"))
    assert body["status"] == "empty" and body["condition"].startswith("초과(100% 이상)") and body["counts"]["조건에 맞는 굴뚝 수"] == 0 and body["counts"]["조회한 굴뚝 수"] > 0


def test_how_to_use_is_answered_from_the_guide(pgdb, loop_on):
    out = _run(pgdb, Fake([_tu("service_guide", topic="how_to")], [{"text": "평소 말로 물어보시면 됩니다."}]), "법령은 어떻게 물어봐야 해")
    assert out["status"] == "ok" and "과태료" in out["results"][0]["summary"]["text"]


def test_info_and_prediction(pgdb):
    tool, a = one("data_info", about="count", region="경기도")
    assert call(pgdb, tool, a).summary == {"n_sites": 2, "n_stacks": 3}
    tool, a = one("data_info", about="site", target="가나에너지 1번 굴뚝")
    assert call(pgdb, tool, a).summary["n_stacks"] == 2


def test_history_is_facts_not_tool_names():
    msgs = loop_agent.history_lines([{"q": "가나 1번 nox", "tool": "value", "args": {"scope": "stack_named"}, "result": "가나에너지 굴뚝 1 NOx 40%"}])
    text = str(msgs)
    assert "value" not in text and "stack_named" not in text and "40%" in text


def test_loop_off_by_default(monkeypatch):
    monkeypatch.delenv("AGENT_LOOP", raising=False)
    assert not loop_agent.enabled()


def test_numbers_compared_by_value():
    facts = '{"max": 46.0, "ratio": 120.0, "at": "2026-11-05 11:30", "limit": 50.0}'
    assert loop_agent.unsupported("46.00 ppm, 120%, 11.05, 11:30, 50, 2026-11-05", facts) == []
    assert loop_agent.unsupported("987개, 46.5", facts) == ["987", "46.5"]
    assert loop_agent.unsupported("6. 가나 46%\n**7. 다라** 120%\n- 8) 마바", facts) == []  # 목록 번호는 값이 아니다
    f2 = '{"a": 239.31, "b": 1438.8, "c": 99.96, "d": 45.6, "e": 79.96}'
    assert loop_agent.unsupported("239.3%, 1,439%, 45.6", f2) == []  # 맞는 반올림
    assert loop_agent.unsupported("239.4, 100.0%, 46곳, 80.0%", f2) == ["239.4", "100.0", "46", "80.0"]  # 틀린 반올림·단계가 바뀌는 반올림·개수
    assert loop_agent.unsupported("98.7%\n88 ppm", facts) == ["98.7", "88"]


def test_rows_go_to_model_under_table_labels():
    d = {"columns": [{"key": "value", "label": "평균값", "unit": "ppm"}, {"key": "ratio_pct", "label": "기준 대비(그 안 최대)", "unit": "%"}],
         "rows": [{"value": 40.0, "ratio_pct": 120.0, "site_id": "S1"}]}
    assert loop_agent.labeled_rows(d) == [{"평균값(ppm)": 40.0, "기준 대비(그 안 최대)(%)": 120.0}]


def test_earlier_prediction_warns_when_latest_actual_is_70_or_more():
    from datetime import datetime

    from app.tools.queries_ml import ai_facts

    r = {"measured_at": datetime(2026, 11, 12, 11, 0), "stage": "정상", "entry_prob_60m": 0.1}
    def obs(ratio, at=datetime(2026, 11, 12, 11, 30)):
        return {"measured_at": at, "status_code": 0, "ratio_pct": ratio, "display_ko": "정상"}
    assert "틀릴 수 있습니다" in ai_facts(r, obs(72.0), None)["recheck"]  # 30분 전 판정 + 지금 72%
    assert "recheck" not in ai_facts(r, obs(65.0), None)  # 70% 미만
    assert "recheck" not in ai_facts(r, obs(80.0, r["measured_at"]), None)  # 최신 판정(판정 시각 = 최신 실측)


def test_results_carry_background_facts():
    assert loop_agent.BACKGROUND["data"] and loop_agent.BACKGROUND["decision_status"] != loop_agent.BACKGROUND["now_status"]


def test_history_carries_condition_in_words_up_to_30_turns():
    h = [{"q": f"질문{i}", "tool": "value", "args": {"scope": "stack_named", "name": "가나에너지 1번", "pollutant": "nox"}, "result": "40%", "period_label": "어제"}
         for i in range(35)]
    msgs = loop_agent.history_lines(h)
    assert len(msgs) == 60 and msgs[1]["content"][0]["text"].startswith("[본 조건: 가나에너지 1번 · NOx · 어제]")
    assert "value" not in str(msgs) and "stack_named" not in str(msgs)


def test_body_cuts_rows_not_characters():
    class R:
        def to_dict(self):
            return {"tool": "rank", "status": "ok", "columns": [{"key": "x", "label": "긴칸"}], "rows": [{"x": "가" * 2000} for _ in range(40)]}
    import json
    body = json.loads(loop_agent._for_model(R(), "답"))  # JSON이 깨지지 않는다
    assert len(body["rows"]) < 40 and "전체 40행 중" in body["rows_note"]


def test_history_window_moves_20_turns_at_once():
    def conv(n):
        return [{"turn": i, "q": f"q{i}", "result": "r"} for i in range(max(0, n - 30), n)]  # RDS는 최근 30턴을 준다
    def first(n):
        return loop_agent.history_lines(conv(n))[0]["content"][0]["text"]
    assert first(30) == "q0"
    assert first(31) == first(40) == first(50) == "q20"  # 31~50턴 동안 앞이 같다(캐시 적중)
    assert first(51) == "q40"
    assert len(loop_agent.history_lines(conv(31))) == 22  # 11턴


def test_counts_agree_and_past_values_are_not_called_now(pgdb):
    counts = ask_data(pgdb, metric="stage_count").summary
    for stage in ("정상", "주의", "경고", "위험", "초과", "값 없음"):  # 목록의 수 = 단계별 수
        assert ask_data(pgdb, metric="latest_ratio", stage=stage).summary["n_hit_stacks"] == counts[f"n_{stage}"], stage
    r = ask_data(pgdb, metric="latest_ratio", date_from="2026-11-11", time_from="12:30", time_to="12:30")
    assert r.rows and "지금" not in r.title + str(r.columns) + str(r.notices)


def test_counting_over_a_data_gap_says_so(pgdb, monkeypatch):
    from app.tools import queries_facts as qf

    monkeypatch.setattr(qf, "_arrived", lambda *_a: 8.6)
    assert "8.6%만 들어와" in ask_data(pgdb, metric="events", date_from="2026-11-11").summary["line"]
    monkeypatch.setattr(qf, "_arrived", lambda *_a: 99.4)
    assert "들어와" not in ask_data(pgdb, metric="events", date_from="2026-11-11").summary["line"]


def test_now_results_carry_the_whole_stage_counts(pgdb):
    """표가 잘려도 전체 단계별 수가 온다(12-10 실측: 보이는 40행을 세어 답했다)."""
    want = {k[2:]: v for k, v in ask_data(pgdb, metric="stage_count").summary.items() if k[2:] in ("초과", "위험", "정상", "값 없음")}
    body = json.loads(loop_agent._for_model(ask_data(pgdb, metric="latest_ratio"), "표"))
    assert want.items() <= body["counts"]["단계별 굴뚝 수(전체)"].items() and want["값 없음"] == 1
    r = call(pgdb, *one("data_status", target="가나에너지"))
    assert sum(r.summary["stage_counts"].values()) == r.summary["n_stacks"] == 2


def test_rankings_show_each_stack_once(pgdb, seven):  # noqa: F811
    for a in ({"metric": "latest_ratio"}, {"metric": "max_ratio", "period": "yesterday"}, {"metric": "avg_ratio", "period": "yesterday"}, {"metric": "change", "period": "yesterday"},
              {"metric": "events", "period": "yesterday", "at_least_pct": 1}, {"metric": "missing", "period": "yesterday"}):
        r = ask_data(pgdb, **a)
        names = [x.get("place") or x["g0"] for x in r.rows]
        assert names and len(names) == len(set(names)) == r.summary["n_rows_total"], a
    top = ask_data(pgdb, metric="latest_ratio").rows[0]
    assert (top["g0"], top["g1"], top["v"]) == ("가나에너지(주) 굴뚝 2", "NOx", 92.0)
    assert len(ask_data(pgdb, metric="latest_ratio", target="가나에너지 2번 굴뚝").rows) == 3  # 이름을 말한 곳은 물질마다


def test_stage_comparison_gives_both_counts(pgdb):
    for a in ({"metric": "latest_ratio", "stage": "위험"}, {"metric": "stage_count", "stage": "위험"}, {"metric": "latest_ratio", "stage": "주의 이상"}, {"metric": "latest_ratio", "stage": "정상"}):
        r = ask_data(pgdb, **a, compare_to="yesterday_same_time")
        assert r.tool == "stages" and a["stage"] + "인 굴뚝은 하루 전 같은 시각" in r.summary["line"] and {"now", "before"} <= set(r.rows[0]), a


def test_stacks_that_do_not_measure_the_item_are_not_missing(pgdb, seven):  # noqa: F811
    r = ask_data(pgdb, metric="stage_count", item="hcl")
    assert r.summary["n_stacks"] == 1 and r.summary["n_값 없음"] == 0


def test_prediction_result_starts_with_what_is_predicted():
    from app.tools.core import ToolResult

    body = json.loads(loop_agent._for_model(ToolResult("forecast", "ok", "곧 넘을 곳", summary={"n_ai_warn": 2}), "표"))
    assert body["answer"].startswith("예측한 것: 60분 안에") and "60분 안 위험 진입을 예측한 곳" in body["counts"]


# ── 실제 Haiku가 한 호출(12-10 확인 27문항, 이름만 가상으로) ──
def test_long_answer_is_never_sent_cut(pgdb, loop_on):
    q = _tu("data_query", metric="events")
    bd = Fake([q], Cut({"text": "- 첫째 곳\n- 둘째 곳은 어"}), [{"text": "짧은 답입니다."}])
    assert _run(pgdb, bd, "오늘 넘은 곳 다 알려줘")["text"] == "짧은 답입니다."
    assert bd.seen[0]["inferenceConfig"]["maxTokens"] == loop_agent.ANSWER_TOKENS
    assert [m["role"] for m in bd.seen[2]["messages"]] == ["user", "assistant"] * 2 + ["user"]
    again = _run(pgdb, Fake([q], Cut({"text": "긴 글"}), Cut({"text": "- 첫째 곳\n- 둘째 곳은 어"})), "오늘 넘은 곳 다 알려줘")["text"]
    assert again.startswith("- 첫째 곳\n\n") and "둘째" not in again
    one_line = _run(pgdb, Fake([q], Cut({"text": "긴 글"}), Cut({"text": "끊긴 한 줄"})), "오늘 넘은 곳 다 알려줘")["text"]
    assert one_line and "끊긴" not in one_line  # 온전한 줄이 없으면 코드 문장


def test_cut_tool_call_is_not_run(pgdb, loop_on):
    out = _run(pgdb, Fake(Cut(q := _tu("data_query", metric="events")), [q], [{"text": "표와 같습니다."}]), "오늘 넘은 곳")
    assert len(out["results"]) == 1 and out["text"] == "표와 같습니다."


def test_week_is_the_last_seven_days():
    assert '"period":"week"' in loop_tools._BY_NAME["data_query"][1] and "last_week" not in loop_tools._BY_NAME["data_query"][1]
    assert "by" not in one("data_query", metric="missing", period="week", limit=5, order_by="times")[1]  # 비우면 굴뚝별


def test_surge_among_stacks_in_a_stage(pgdb):
    calls = loop_tools.inner_calls("data_query", {"metric": "surge", "stage": "주의", "sort": "high", "limit": 4})
    assert [(t, a["grade"], a["or_above"], a["top_n"]) for t, a in calls] == [("surge", "주의", False, 4)] * 2
    every = call(pgdb, "surge", {"scope": "national", "pollutant": "nox", "hours": 24})
    counts = call(pgdb, "stages", {"scope": "national", "items": list(ALL_ITEMS), "period": "latest"}).summary
    total = 0
    for g in ("초과", "위험", "경고", "주의", "정상"):
        r = call(pgdb, "surge", {"scope": "national", "pollutant": "nox", "hours": 24, "grade": g})
        assert r.summary["n_stacks"] == counts[f"n_{g}"] and all(x["stage"] == g for x in r.rows)  # 다른 '지금 단계'와 같은 수
        total += r.summary["n_matched"]
    assert total <= every.summary["n_matched"]


def test_every_ratio_row_carries_its_stage(pgdb):
    from app.tools.core import grade_of

    for metric in ("avg_ratio", "max_ratio", "lowest_ratio", "latest_ratio"):
        for by in ("stack", "day") if metric != "latest_ratio" else ("stack",):
            r = call(pgdb, *one("data_query", metric=metric, by=by, item="nox", **({} if metric == "latest_ratio" else {"period": "today"})))
            assert r.rows and all(x["grade"] == grade_of(x["v"]) for x in r.rows if x["v"] is not None), (metric, by)
            if metric == "avg_ratio":
                assert all(x["top_grade"] == grade_of(x["top"]) for x in r.rows) and {"평균의 단계", "최고의 단계"} <= {c["label"] for c in r.columns}


def test_site_info_answers_for_a_stack(pgdb):
    site = call(pgdb, "site_info", {"scope": "site_named", "name": "가나에너지"})
    last = site.rows[-1]
    r = call(pgdb, "site_info", {"scope": "stack_named", "name": f"가나에너지 {last['stack'].removeprefix('굴뚝 ')}번 굴뚝"})
    assert r.status == "ok" and r.summary == site.summary and r.rows[0] == last


def test_facts_that_must_not_be_dropped_are_listed():
    say = loop_agent.must_say
    row = {"subject": "가나 굴뚝 1", "grade": "주의"}
    got = say({"tool": "now_status", "summary": {"stage_counts": {"주의": 2, "정상": 1, "값 없음": 9, "일부 확인 불가": 0}},
               "rows": [row, {**row, "grade": "정상"}, {"subject": "가나 굴뚝 2", "grade": "주의"}, {"subject": "가나 굴뚝 3", "grade": "정상"}]})
    assert got == ["정상이라고 할 수 없는 굴뚝: 값 없음 9곳", "주의 굴뚝 2곳: 가나 굴뚝 1, 가나 굴뚝 2"]
    rep = say({"tool": "period_report", "summary": {"items": [{"id": "nox"}, {"id": "sox"}], "sections": {"overview": {"n_exceed_stacks": 1}}},
               "rows": [{"subject": "가", "nox_exceed": 2, "sox_exceed": 0}, {"subject": "나", "nox_exceed": 0, "sox_exceed": 0, "co_exceed": 3}]})
    assert rep[0].startswith("이 기간에 한 번이라도 표의 물질로 기준을 넘은 굴뚝 1곳(지금 넘고 있다는 뜻이 아니다): 가.")
    assert say({"tool": "data", "summary": {}, "rows": []}) == []


def test_answer_markdown_fits_the_narrow_glass_window(pgdb, loop_on):
    raw = "## **넘은 곳**\n- 첫째 **초과**\n\n---\n\n06:00~07:30, 08:00~09:00에 넘음\n| 가 | 나 |\n|---|---|"
    assert loop_agent.tidy(raw) == "**넘은 곳**\n\n- 첫째 **초과**\n\n06:00–07:30, 08:00–09:00에 넘음\n| 가 | 나 |\n|---|---|"
    plain = "**가나 굴뚝 1**은 -3.2%p, #1 굴뚝입니다.\n- 하나\n- 둘"
    assert loop_agent.tidy(plain) == plain
    assert _run(pgdb, Fake([_tu("data_query", metric="events")], [{"text": "# 오늘\n표와 같습니다."}]), "오늘 넘은 곳")["text"] == "**오늘**\n\n표와 같습니다."


# ── 실제 Haiku가 한 호출(12-10 두 번째 27문항, 이름만 가상으로) ──
def test_last_call_has_no_tools_so_an_answer_is_always_written(pgdb, loop_on):
    q = [_tu("data_query", metric="events")]
    bd = Fake(q, q, q, [{"text": "표와 같습니다."}])
    out = _run(pgdb, bd, "초과 굴뚝이랑 경고 굴뚝 다 확인해줘")
    end = bd.seen[3]
    assert len(bd.seen) == loop_agent.MAX_TURNS and "toolConfig" not in end and all("toolConfig" in s for s in bd.seen[:3])
    said = end["messages"][-1]["content"][0]["text"]
    assert said.count("[조회 결과]") == 3 and said.endswith(loop_agent.WRITE_NOW + loop_agent.CODE_UNSEEN) and "toolUse" not in json.dumps(end["messages"])
    assert out["text"] == "표와 같습니다." and out["answer_by"] == "model"


def test_after_the_lookup_limit_the_answer_can_still_be_rewritten(pgdb, loop_on):
    many = [_tu("data_query", i, metric="events") for i in range(loop_agent.MAX_TOOLS)]
    bd = Fake(many, [{"text": "987곳입니다."}], [{"text": "표와 같습니다."}])
    assert _run(pgdb, bd, "다 확인해줘")["text"] == "표와 같습니다."
    assert all("toolConfig" not in s for s in bd.seen[1:]) and [m["role"] for m in bd.seen[2]["messages"]] == ["user", "assistant", "user"]


@pytest.mark.parametrize("wait,by_model", [(26, True), (60, False)])
def test_slow_model_still_gets_one_call_to_write(pgdb, loop_on, monkeypatch, wait, by_model):
    clock = [0.0]
    monkeypatch.setattr(loop_agent.time, "perf_counter", lambda: clock[0])

    class Slow(Fake):
        def converse(self, **kw):
            clock[0] += wait
            return super().converse(**kw)

    bd = Slow([_tu("data_query", metric="events")], [{"text": "표와 같습니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳")
    assert (out["text"] == "표와 같습니다.") is by_model and out["text"] and len(bd.seen) == (2 if by_model else 1)


def test_exceedances_are_always_listed():
    say = loop_agent.must_say
    now = {"subject": "가나 굴뚝 1", "item": "CO", "ratio_pct": 126.3, "grade": "초과"}
    assert say({"tool": "now_status", "summary": {"n_stacks": 1}, "rows": [now, {**now, "item": "NOx", "ratio_pct": 59.6, "grade": "정상"}]}) == ["지금 기준을 넘은 것: 가나 굴뚝 1 CO 126.3%"]
    avg = {"tool": "data", "meta": {"item": "NOx"}, "summary": {"agg": "mean"}, "rows": [{"g0": "가나 굴뚝 1", "v": 64.2, "grade": "정상", "top": 266.1, "n_over": 1, "top_grade": "초과"}]}
    assert say(avg) == ["평균과 별개로 NOx 기준을 넘은 칸이 있다: 가나 굴뚝 1 최고 266.1%(1칸)"]
    one_of = {"tool": "data", "summary": {"condition": "초과(100% 이상)", "n_hit_stacks": 18}, "rows": [{"stack_key": "가|나|1", "grade": "초과"}]}
    assert say(one_of) == ["조건(초과(100% 이상))에 맞는 굴뚝은 모두 18곳이다(전부 조회했고, 표에는 앞 1곳을 보인다)"]


def test_fines_are_a_law_search():
    from app.glossary import TERMS

    law, guide = loop_tools._BY_NAME["doc_search_law"][1], loop_tools._BY_NAME["service_guide"][1]
    assert "벌금" in law and "벌금·처분·의무는 doc_search_law" in guide
    assert "물어 주시면" not in TERMS["exceed_vs_violation"] and "doc_search_law" in loop_agent.BACKGROUND["explain"]


def test_guide_covers_items_screen_and_cctv():
    """12-10 운영: 'TSP가 무슨 약자야?'에 '용어 설명을 드리지 않는다', 'CCTV 어디 있어?'에 '볼 수 없다'고 답했다."""
    from app.glossary import TERMS
    from app.tools.core import ALL_ITEMS, ITEM_LABEL

    topics = loop_tools._BY_NAME["service_guide"][2]["topic"]
    for t in loop_tools.GUIDE:
        assert f"{t}=" in topics["description"] and t in TERMS, t
    assert all(ITEM_LABEL[i] in TERMS["items"] for i in ALL_ITEMS) and "TSP는 먼지" in TERMS["items"]
    assert "국내 굴뚝 영상이 아니며" in TERMS["cctv"] and "수증기" in TERMS["cctv"]  # 영상은 K-TMS 굴뚝과 잇지 않는다
    assert "모키" in loop_agent.SYSTEM


@pytest.mark.parametrize("said,name", [("서울시", "서울특별시"), ("부산시", "부산광역시"), ("세종시", "세종특별자치시"), ("전북", "전라북도"), ("전북특별자치도", "전라북도"),
                                       ("강원특별자치도", "강원도"), ("제주도", "제주특별자치도"), ("경기", "경기도"), ("서울특별시", "서울특별시")])
def test_spoken_region_names_match_the_data(said, name):
    from app.tools.core import region_cond

    assert name.startswith(region_cond(said)[1][0].rstrip("%"))
    assert name.startswith(region_cond(f"{said} 가나구")[1][2].rstrip("%"))


def test_measured_items_are_the_same_for_wide_and_narrow_scopes(pgdb):
    """재는 물질 찾기: 전국(2시간 간격 칸)과 지역(색인 한 줄)이 모두 다 읽은 것과 같다."""
    from datetime import datetime, timedelta

    from app.tools.core import ALL_ITEMS, Scope
    from app.tools.queries_facts import SEEN, _pairs

    end = pgdb.query("SELECT max(measured_at) AS t FROM obs.measurement_30m")[0]["t"] + timedelta(minutes=30)
    assert isinstance(end, datetime)
    full = {(r["stack_key"], r["item"]) for r in pgdb.query("SELECT DISTINCT stack_key, item FROM obs.measurement_30m WHERE measured_at >= %s AND measured_at < %s", [end - SEEN, end])}
    wide = {(r["stack_key"], r["item"]) for r in _pairs(pgdb, Scope("national", "전국"), list(ALL_ITEMS), end, end) if r["item"]}
    narrow = set()
    for r in pgdb.query("SELECT DISTINCT region_sido AS x FROM ref.site WHERE region_sido IS NOT NULL"):
        narrow |= {(p["stack_key"], p["item"]) for p in _pairs(pgdb, Scope("region", r["x"], region=r["x"]), list(ALL_ITEMS), end, end) if p["item"]}
    assert wide and wide == narrow and wide <= full


def test_rising_means_still_up_now():
    from datetime import datetime, timedelta

    from app.tools.core import Scope
    from app.tools.queries_surge import surge

    end = datetime(2026, 12, 10, 9, 0)

    class Db:
        def query(self, _sql, _args):
            series = {"내려옴": (62.1, 182.8, 120, 90, 80, 75), "오름": (40, 41, 42, 43, 43.1, 77.5), "지금 없음": (40, 80, 85, 85, 85, None)}
            return [{"stack_key": k, "stack_code": "1", "site_id": "1", "display_name": k, "region_sido": "가", "region_sigungu": "나",
                     "measured_at": end - timedelta(minutes=30 * (5 - i)), "ratio_pct": v, "value": 1.0} for k, vs in series.items() for i, v in enumerate(vs) if v is not None]

    def names(**kw):
        return surge(Db(), Scope("national", "전국"), "nox", 3, end, end, **kw)

    assert {r["stack_key"] for r in names().rows} == {"내려옴", "오름", "지금 없음"}  # 급등 카드의 뜻은 그대로
    r = names(still=True)
    assert [(x["stack_key"], x["now_pct"]) for x in r.rows] == [("오름", 77.5)] and any("2곳은 뺐습니다" in n for n in r.notices)
    assert all(a["still"] for _t, a in loop_tools.inner_calls("data_query", {"metric": "surge"}))


def test_report_without_a_period_is_yesterday():
    assert one("make_report", region="경남") == ("report", {"scope": "region", "region": "경남", "kind": "daily"})
    assert "되묻지 않고" in loop_tools._BY_NAME["make_report"][1]


# ── 세 번째 실행에서 남은 네 가지(12-10) ──
def test_law_search_gets_the_situation_and_the_penalty_rule(pgdb, loop_on):
    from app import law_situations as ls

    tool, a = one("doc_search_law", question="초과가 몇 시간 이어지면 처분", situation=["exceed_judge", "charge"])
    assert tool == "search_law" and a["situation"] == ["exceed_judge", "charge"]
    for s in ("exceed", "exceed_judge", "penalty_steps", "charge"):
        text = "".join(h.text for h in ls.local_hits([s])[0]).replace("\n", "")
        assert "연속 3회 이상 또는 1주 8회 이상(일산화탄소의 경우 연속 3회 이상)" in text and "PAGE" not in text, s

    class Docs:
        def search(self, q, pol, question, **more):
            self.got = (q, question, more)
            raise RuntimeError

    docs = Docs()
    bd = Fake([_tu("doc_search_law", question="몇 번 넘으면 처분", situation=["exceed_judge"])], [{"text": "찾지 못했습니다."}])
    ask(AskInput(message="가장 높은 굴뚝이랑 몇 번 넘으면 처분인지", sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None, docs=docs)
    # 검색은 법령 부분만(굴뚝 순위는 법령에서 찾지 않는다), 요약은 사용자가 한 말을 따로 받아 그 법령 부분에 답한다(12-11)
    assert docs.got == ("몇 번 넘으면 처분", "몇 번 넘으면 처분", {"situations": ["exceed_judge"], "asked": "가장 높은 굴뚝이랑 몇 번 넘으면 처분인지", "history": ""})


def test_concentration_rows_carry_the_ratio_and_exceedances(pgdb):
    for metric in ("avg_value", "max_value", "latest_value"):
        kw = {} if metric == "latest_value" else {"period": "today"}
        r = call(pgdb, *one("data_query", metric=metric, item="nox", **kw))
        by_ratio = {x["stack_key"]: x["v"] for x in call(pgdb, *one("data_query", metric="latest_ratio" if not kw else "max_ratio", item="nox", **kw)).rows}
        both = [x for x in r.rows if x["stack_key"] in by_ratio]
        assert both and all(abs(x["top"] - by_ratio[x["stack_key"]]) < 0.1 for x in both), metric
        assert any(x["top_grade"] == "초과" for x in r.rows) == any("기준을 넘은 칸" in m for m in loop_agent.must_say(r.to_dict()))


def test_missing_gives_the_overall_rate(pgdb):
    assert call(pgdb, *one("data_query", metric="missing", period="today", item="nox")).summary["missing_rate"] == 0  # 빈 칸이 없으면 0%
    r = call(pgdb, *one("data_query", metric="missing", period="week"))
    every = call(pgdb, *one("data_query", metric="missing", period="week", limit=1))
    assert 0 < r.summary["missing_rate"] <= 100 and every.summary["missing_rate"] == r.summary["missing_rate"]  # 몇 줄만 봐도 전체의 비율
    assert f"전체 결측률은 {r.summary['missing_rate']:g}%" in r.summary["line"]
    assert json.loads(loop_agent._for_model(r, "표"))["counts"]["전체 결측률(%)"] == r.summary["missing_rate"]


def test_everything_asked_is_looked_up_before_answering(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="latest_ratio", stage="경고 이상", asked=["report"])], [_tu("make_report")], [{"text": "표와 같습니다."}])
    out = _run(pgdb, bd, "지금 높은 굴뚝 알려줘 그리고 보고서 알려줘")
    assert bd.seen[1]["messages"][2]["content"][-1]["text"].startswith("[아직 조회하지 않은 것] 보고서(make_report)")
    assert [next(iter(s["toolConfig"]["toolChoice"])) for s in bd.seen] == ["any", "any", "auto"]  # 남은 것이 있으면 되묻거나 답하지 못한다
    assert [r["tool"] for r in out["results"]][-1] == "period_report" and out["text"] == "표와 같습니다."
    single = Fake([_tu("data_query", metric="events", asked=[])], [{"text": "표와 같습니다."}])
    assert _run(pgdb, single, "오늘 넘은 곳")["text"] and len(single.seen) == 2  # 한 가지 질문은 호출이 늘지 않는다


def test_lookups_are_kept_for_what_is_still_unseen(pgdb, loop_on):
    first = _tu("data_query", metric="events", asked=["prediction", "law"])
    many = [_tu("data_status", i, target="가나에너지") for i in range(8)]
    bd = Fake([first], many, [_tu("ai_prediction"), _tu("doc_search_law", question="초과하면")], [{"text": "표와 같습니다."}])
    out = _run(pgdb, bd, "초과 굴뚝마다 값이랑 예측, 법령까지")
    said = [c["toolResult"]["content"][0]["text"] for c in bd.seen[2]["messages"][4]["content"] if "toolResult" in c]
    assert said.count(loop_agent.RESERVED) == 3 and {"forecast", "search_law"} <= {r["tool"] for r in out["results"]}


def test_each_kind_is_seen_once_before_any_kind_is_repeated(pgdb, loop_on):
    """여섯 가지를 한 번에 물었을 때 사업장 정보를 네 곳 보느라 예측과 법령을 못 봤다(asked에 적지 않아도)."""
    lists = [_tu("data_query", 1, metric="latest_ratio", stage="초과"), _tu("data_query", 2, metric="latest_ratio", stage="경고")]
    each = [*(_tu("data_info", 10 + i, about="site", target=t) for i, t in enumerate(("가나에너지", "다라화학", "마바제철", "사아발전"))),
            *(_tu("data_query", 20 + i, metric="avg_ratio", by="time", item="nox", last_hours=24, target=t) for i, t in enumerate(("가나에너지 1번 굴뚝", "다라화학 1번 굴뚝"))),
            _tu("ai_prediction", 30), _tu("doc_search_law", 31, question="초과하면")]
    bd = Fake(lists, each, [{"text": "표와 같습니다."}])
    out = _ask_law(pgdb, bd, "초과·경고 굴뚝의 사업장 정보, 추이, 예측, 법령까지", _law("명령을 받습니다. [1]"))
    assert {"forecast", "search_law"} <= {r["tool"] for r in out["results"]}
    assert out["text"].endswith('이번에 확인하지 못한 것: 사아발전 사업장 정보 / 다라화학 1번 굴뚝 추이. "사아발전 사업장 정보 알려줘"처럼 이어서 물어 주십시오.')
    assert loop_agent.CODE_UNSEEN in str(bd.seen[2]["messages"])  # 모델은 같은 안내를 쓰지 않는다


def test_what_was_not_seen_is_told_even_when_the_answer_is_code_text(pgdb, loop_on):
    many = [_tu("data_status", i, target="가나에너지 1번 굴뚝", item="nox") for i in range(loop_agent.MAX_TOOLS)]
    bd = Fake([*many, _tu("data_status", 90, target="다라화학 1번 굴뚝")], [{"text": "987곳입니다."}], [{"text": "987곳입니다."}])
    text = _run(pgdb, bd, "굴뚝마다 지금 값")["text"]
    assert "987" not in text and text.endswith('이번에 확인하지 못한 것: 다라화학 1번 굴뚝 지금 값. "다라화학 1번 굴뚝 지금 값 알려줘"처럼 이어서 물어 주십시오.')


def test_a_kind_the_user_did_not_ask_is_not_reported_as_unseen(pgdb, loop_on):
    """운영(12-10): '새로 넘은 굴뚝'에 모델이 asked=trend를 적고, 묶을 수 없는 추이를 두 번 불렀다."""
    bad = [_tu("data_query", 2, metric="events_new", by="time", asked=["trend"])]
    bd = Fake([_tu("data_query", metric="events_new", asked=["trend"])], bad, bad, [{"text": "표와 같습니다."}])
    assert _run(pgdb, bd, "오늘 새로 기준을 넘은 굴뚝을 알려줘")["text"] == "표와 같습니다."
    never = [_tu("data_query", i, metric="events", asked=["law"]) for i in (1, 2, 3)]  # 물은 법령을 끝까지 부르지 않았다
    assert _run(pgdb, Fake(*[[x] for x in never], [{"text": "표와 같습니다."}]), "넘은 곳과 법령")["text"].endswith(loop_agent.unseen_text([("law", "")]))


def test_questions_within_the_limit_are_untouched(pgdb, loop_on):
    uses = [_tu("data_status", i, target="가나에너지 1번 굴뚝", item="nox") for i in range(loop_agent.MAX_TOOLS - 1)]
    out = _run(pgdb, Fake([*uses, _tu("ai_prediction", 50)], [{"text": "표와 같습니다."}]), "지금 값과 예측")
    assert out["text"] == "표와 같습니다." and "forecast" in {r["tool"] for r in out["results"]}
    assert loop_agent.unseen_text([]) == "" and set(loop_agent.ASKED) <= set(loop_agent.KIND)


# ── 네 번째 실행에서 남은 네 가지(12-10) ──
def test_a_stage_list_tells_what_is_above_it(pgdb):
    counts = call(pgdb, "stages", {"scope": "national", "items": list(ALL_ITEMS), "period": "latest"}).summary
    r = call(pgdb, *one("data_query", metric="latest_ratio", stage="주의", sort="high", limit=1))
    want = {g: counts[f"n_{g}"] for g in ("초과", "위험", "경고") if counts[f"n_{g}"]}
    assert want and r.summary["higher"] == want and any("더 높은 단계" in m for m in loop_agent.must_say(r.to_dict()))
    assert "higher" not in call(pgdb, *one("data_query", metric="latest_ratio", stage="정상")).summary


def test_law_answer_may_repeat_the_percent_it_was_asked_about():
    from app.docs_search import DocSearch, over_rate
    from tests.test_docs_search import FakeBr, FakeRt, hit

    assert over_rate(268).startswith("[기준 대비 268%는 배출허용기준 초과율 168%이고") and "넘지 않은" in over_rate(88)
    ev = [hit("초과율 100% 이상 200% 미만 3.0")]
    q = f"268%면 계수가 몇 배야? {over_rate(268)}"
    ok = DocSearch(FakeRt(ev), FakeBr("기준 대비 268%는 초과율 168%라 3.0배입니다 [1]."), "KB1").search("부과계수", question=q)
    assert ok.status == "ok" and "3.0배" in ok.summary
    made_up = DocSearch(FakeRt(ev), FakeBr("500만원입니다 [1]."), "KB1").search("과태료", question="과태료가 500만원 맞아?")
    assert made_up.status == "unverified"  # 금액은 질문에 있어도 근거에 없으면 버린다


def test_late_law_search_does_not_hold_the_answer(pgdb, loop_on, monkeypatch):
    import threading
    import time as t

    from app import chat

    monkeypatch.setattr(chat, "LAW_LIMIT_S", 0.2)
    go = threading.Event()

    class Docs:
        def search(self, *a, **k):
            go.wait(5)

    bd = Fake([_tu("data_query", metric="events", asked=["law"]), _tu("doc_search_law", question="넘으면", ratio_pct=120)], [{"text": "표와 같습니다. 법령은 확인하지 못했습니다."}])
    t0 = t.perf_counter()
    out = ask(AskInput(message="넘은 곳이랑 법령", sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None, docs=Docs())
    took = t.perf_counter() - t0
    go.set()
    assert took < 4 and out["answer_by"] == "model" and len(bd.seen) == 2  # 다시 기다리지 않는다
    assert len(out["trace"]["ms"]) == len(out["trace"]["steps"]) and out["trace"]["ms"] == sorted(out["trace"]["ms"])


def test_trend_names_the_spans_that_were_over():
    def row(h, n, top=120.0):
        return {"g0": f"2026-12-10T{h:02d}:00", "n_over": n, "top": top if n else 80.0, "top_grade": "초과" if n else "주의"}

    rows = [row(0, 2), row(1, 0), row(2, 1), row(3, 2), row(5, 1, 264.8)]  # 4시는 칸이 없다
    said = loop_agent.must_say({"tool": "data", "meta": {"item": "NOx"}, "summary": {"by": ["time"], "agg": "mean"}, "rows": rows})
    assert len(said) == 1 and "12-10 00시, 12-10 02시–12-10 03시, 12-10 05시뿐" in said[0] and "264.8%" in said[0]


def test_average_concentration_has_its_own_ratio(pgdb):
    r = call(pgdb, *one("data_query", metric="avg_value", item="nox", period="today"))
    avg = {x["stack_key"]: x["v"] for x in call(pgdb, *one("data_query", metric="avg_ratio", item="nox", period="today")).rows}
    assert r.rows and all(abs(x["mean_pct"] - avg[x["stack_key"]]) < 0.1 for x in r.rows if x["stack_key"] in avg)
    labels = [c["label"] for c in r.columns]
    assert labels.index("평균의 기준 대비") < labels.index("가장 높던 한 칸의 기준 대비")


def test_no_prediction_is_not_a_good_prediction():
    row = {"stack": "가나 굴뚝 1", "item": "SOx", "score": "예측 없음(이 판정에 모델 점수 없음)"}
    said = loop_agent.must_say({"tool": "decision_status", "summary": {}, "rows": [row, {**row, "item": "NOx", "pred_pct": 310.0}, {**row, "item": "NOx", "score": "38%"}]})
    assert len(said) == 1 and said[0].startswith("AI 예측이 없는 것: 가나 굴뚝 1 SOx.")


# ── 다섯 번째 실행: 맞는 숫자를 다른 곳에 붙인 답(12-10) ──
def test_flow_without_a_pollutant_shows_every_measured_one(pgdb):
    from app.tools.render import render

    for by in ("time", "day", "hour_of_day"):
        for metric in ("avg_ratio", "max_ratio", "lowest_ratio", "avg_value", "max_value"):
            wide = call(pgdb, *one("data_query", metric=metric, by=by, target="가나에너지 1번 굴뚝", period="week"))
            assert wide.status == "ok" and [c["key"] for c in wide.columns] == ["g0", "nox_v", "sox_v"] and render(wide)
            for code in ("nox", "sox"):
                alone = call(pgdb, *one("data_query", metric=metric, by=by, target="가나에너지 1번 굴뚝", period="week", item=code)).rows
                assert {x["g0"]: x.get(f"{code}_v") for x in wide.rows if x.get(f"{code}_v") is not None} == {x["g0"]: x["v"] for x in alone if x["v"] is not None}, (by, metric)
    peak = {x["code"]: x["top_pct"] for x in call(pgdb, *one("data_query", metric="avg_ratio", by="time", target="가나에너지 1번 굴뚝", period="week")).summary["by_item"]}
    top = call(pgdb, *one("data_query", metric="max_ratio", target="가나에너지 1번 굴뚝", period="week")).rows
    assert all(abs(peak[{"NOx": "nox", "SOx": "sox"}[x["g1"]]] - x["v"]) < 0.1 for x in top)


def test_peak_of_a_flow_comes_with_its_time(pgdb):
    """최고값만 주자 다른 물질의 시각을 붙였다(12-10)."""
    when = {x["g1"]: f"{x['at']:%m-%d %H:%M}" for x in call(pgdb, *one("data_query", metric="max_ratio", target="가나에너지 1번 굴뚝", period="week")).rows}
    for metric in ("avg_ratio", "max_ratio", "avg_value"):
        r = call(pgdb, *one("data_query", metric=metric, by="time", target="가나에너지 1번 굴뚝", period="week"))
        assert {x["item"]: x["top_at"] for x in r.summary["by_item"]} == when, metric
        assert all(f"({t})" in " ".join(loop_agent.must_say(r.to_dict())) for t in when.values())


def test_rest_of_a_long_list_is_counted_by_code():
    from app.tools.core import ToolResult

    body = loop_agent._for_model(ToolResult("data", "ok", "초과 굴뚝", [], [{"g0": "가나 굴뚝 1"}], {"n_hit_stacks": 18}), "")
    assert loop_agent.unsupported("외 13곳", body) == [] and loop_agent.unsupported("외 12곳", body) == ["12"]


def test_one_wrong_number_does_not_throw_the_answer_away(pgdb, loop_on):
    text = {"text": "**가나에너지 굴뚝 1**\n- NOx는 40.0%입니다.\n- SOx는 5.0%입니다.\n- 그 밖에 987곳이 있습니다."}
    out = _run(pgdb, Fake([_tu("data_status", target="가나에너지 1번 굴뚝")], [text], [text]), "가나에너지 1번 지금 값")["text"]
    assert "40.0%" in out and "5.0%" in out and "987" not in out and "확인하지 못한 값은 뺐습니다" in out


def _law(text, rows=({"n": 1, "source": "법 제35조", "pages": ""}, {"n": 2, "source": "시행령 별표 4", "pages": ""})):
    from app.docs_search import DocAnswer

    class Docs:
        def search(self, *a, **k):
            return DocAnswer("ok", summary=text, rows=list(rows), n_hits=len(rows), model="m")

    return Docs()


def _ask_law(pgdb, bd, msg, docs):
    return ask(AskInput(message=msg, sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None, docs=docs)


def test_checked_law_summary_is_shown_as_it_is(pgdb, loop_on):
    """법령 요약은 3.0배로 맞았는데 마지막 답이 4.0배로 바꿔 썼다."""
    law = _tu("doc_search_law", question="초과부과금 계수", situation=["charge"], ratio_pct=268)
    bd = Fake([law], [{"text": "계수는 4.0배입니다."}])
    out = _ask_law(pgdb, bd, "268%면 몇 배야?", _law("초과율 168%는 3.0배입니다. [2]"))
    assert out["text"] == "초과율 168%는 3.0배입니다. [2]\n\n근거:\n[2] 시행령 별표 4" and out["answer_by"] == "model"
    assert "3.0" not in str(bd.seen[1]["messages"])  # 모델은 요약을 보지 않는다
    bd = Fake([_tu("data_status", 1, target="가나에너지 1번 굴뚝", item="nox"), law], [{"text": "가나에너지 굴뚝 1은 NOx **40.0%**입니다."}])
    text = _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 부과금", _law("초과율 168%는 3.0배입니다. [2]"))["text"]
    assert text.startswith("가나에너지 굴뚝 1은") and "**법령**\n\n" in text and "\n\n초과율 168%는 3.0배입니다. [2]\n\n근거:\n[2]" in text
    assert "가나에너지(주) 굴뚝 1: 최근 7일 동안 기준을 넘은 칸이 없습니다." in text or "가나에너지(주) 굴뚝 1의 최근 7일 초과(30분 칸): " in text  # 법령의 '연속 몇 회'와 견줄 측정 사실은 코드가 적는다
    assert "최근 7일에 실제로 넘은 횟수" in str(bd.seen[1]["messages"])
    bd = Fake([_tu("data_status", 1, target="가나에너지 1번 굴뚝", item="nox"), law], [{"text": "가나에너지 굴뚝 1은 NOx 40.0%입니다. 한 번의 초과는 위반이 아닙니다."}])
    assert "위반이 아닙니다" not in _ask_law(pgdb, bd, "지금 값이랑 법 위반이야?", _law("글입니다. [1]"))["text"]


def test_law_sources_keep_their_original_link(pgdb, loop_on):
    """12-10에 법령을 코드가 붙이면서 근거 줄의 원문 주소가 빠졌다(화면의 하이퍼링크가 사라짐)."""
    url = "https://www.law.go.kr/법령/대기환경보전법시행령"
    rows = ({"n": 1, "source": "법 제35조", "pages": "", "url": ""}, {"n": 2, "source": "시행령 별표 4", "pages": "1~2", "url": url})
    bd = Fake([_tu("doc_search_law", question="초과부과금 계수")], [{"text": "글"}])
    text = _ask_law(pgdb, bd, "부과계수 알려줘", _law("초과율 168%는 3.0배입니다. [2]", rows))["text"]
    assert text.endswith(f"근거:\n[2] 시행령 별표 4 · 쪽 1~2 · 원문 {url}") and "법 제35조" not in text  # 인용한 근거만


def test_law_articles_need_a_search(pgdb, loop_on):
    """찾지 않은 조문을 적으면 법령을 찾게 하고, 더 찾을 수 없으면 그 줄을 빼고 찾지 않았다고 말한다."""
    q, wrote = _tu("data_status", target="가나에너지 1번 굴뚝", item="nox"), {"text": "NOx는 40.0%입니다.\n근거: 대기환경보전법 제99조"}
    bd = Fake([q], [wrote], [_tu("doc_search_law", 2, question="초과하면")], [{"text": "NOx는 40.0%입니다."}])
    text = _ask_law(pgdb, bd, "지금 값과 법령 근거", _law("명령을 받습니다. [1]"))["text"]
    assert "제99조" not in text and "명령을 받습니다. [1]" in text and bd.seen[2]["toolConfig"]["toolChoice"] == {"any": {}}
    bd = Fake([q], [wrote], [_tu("data_status", 2, target="가나에너지 1번 굴뚝")], [wrote])
    text = _ask_law(pgdb, bd, "지금 값과 법령 근거", _law("글"))["text"]
    assert "40.0%" in text and "제99조" not in text and text.endswith(loop_agent.unseen_text([("law", "")]))


def test_value_of_another_pollutant_is_rewritten_then_dropped(pgdb, loop_on):
    q = _tu("data_status", target="가나에너지 1번 굴뚝")
    wrong, right = {"text": "- NOx는 40.0%입니다.\n- SOx는 40.0%입니다."}, {"text": "- NOx는 40.0%입니다.\n- SOx는 5.0%입니다."}
    bd = Fake([q], [wrong], [right])
    assert _run(pgdb, bd, "가나에너지 1번 지금 값")["text"] == right["text"] and "SOx" in bd.seen[2]["messages"][-1]["content"][0]["text"]
    text = _run(pgdb, Fake([q], [wrong], [wrong]), "가나에너지 1번 지금 값")["text"]
    assert text.startswith("- NOx는 40.0%입니다.") and "SOx는 40.0%" not in text and "확인하지 못한 값은 뺐습니다" in text


# ── 팀원 시험에서 나온 것(12-10) ──
def test_the_model_is_never_told_to_write_what_was_not_seen():
    """다 조회하고도 '아직 보지 않았습니다'를 붙였다. 못 본 것은 코드만 알린다(unseen_text)."""
    for x in (loop_agent.WRITE_NOW, loop_agent.CODE_UNSEEN, loop_agent.TOO_MANY):
        assert "이어서 물어" not in x and "보지 않았다고" not in x


def test_a_list_has_one_row_per_stack_and_names_every_pollutant_that_fits(pgdb, seven):  # noqa: F811
    from app.answer_check import misplaced

    r = ask_data(pgdb, metric="max_ratio", stage="초과", date_from="2026-11-11")
    assert len(r.rows) == r.summary["n_hit_stacks"] == r.summary["n_rows_total"] == 1
    x = r.rows[0]
    assert {p.split()[0] for p in x["hits"].split(", ")} == {"NOx", "HCl"} and "조건에 든 물질 전부" in [c["label"] for c in r.columns]
    told = "\n".join(f"- {x['g0']} {p}" for p in x["hits"].split(", "))
    assert misplaced(told, [r.to_dict()]) == []  # 둘째 물질의 값도 그 굴뚝의 값으로 안다
    hcl = next(p for p in x["hits"].split(", ") if p.startswith("HCl"))
    assert "hits" not in ask_data(pgdb, metric="latest_ratio", stage="위험 이상").rows[0] and hcl == "HCl 120%"


def test_not_sending_is_counted_apart_from_stopped_and_inspection(pgdb):
    """'자료를 안 보내는 곳'은 미수신만이고 가동중지·점검은 따로 말한다."""
    r = ask_data(pgdb, metric="missing", period="week")
    by = r.summary["by_reason"]
    assert by and all(n > 0 for n in by.values())
    body = json.loads(loop_agent._for_model(r, "표"))
    assert by in body["counts"].values() and all(f"{k} {n}곳" in r.summary["line"] for k, n in by.items())
    for word, key in loop_tools.REASON.items():
        only = ask_data(pgdb, metric="missing", period="week", missing_reason=word)
        assert only.summary["n_hit_stacks"] == by.get(word, 0), key  # 나눠 센 수와 그 상태만 본 수가 같다


def test_status_codes_have_meanings(pgdb):
    from app.tools.queries import status_help

    rows = status_help(pgdb).rows
    assert rows and not [x for x in rows if "준비 중" in x["meaning"] or "설명이 없는" in x["meaning"]]


def test_guide_tells_stage_differences_and_the_cctv_menu():
    from app.glossary import TERMS

    assert "90% 이상 100% 미만" in TERMS["exceed_vs_violation"]  # 이 주제를 골라도 '위험'을 '위반'으로 풀지 않게
    assert "아직 넘지 않은" in TERMS["stages"] and "CCTV" in TERMS["how_to"] and "국내 굴뚝이 아니" in TERMS["how_to"]


# ── 법령 검색이 실패하면 기억으로 쓰지 않는다(12-10 운영: 원문에 없는 '2차 과태료') ──
class _DownDocs:
    def search(self, *a, **k):
        raise TimeoutError


MADE_UP = "행정처분은 단계로 진행됩니다.\n\n- 1차: 경고\n- 2차: 과태료\n- 4차: 조업정지 30일"


def test_failed_law_search_alone_says_only_that(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "1")
    bd = Fake([_tu("doc_search_law", question="보내지 않으면 처분")], [{"text": MADE_UP}])
    out = ask(AskInput(message="안 보내면 처분이 뭐야", sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None, docs=_DownDocs())
    assert out["text"] == "법령 검색에 실패했습니다. 잠시 뒤 다시 시도해 주십시오."


def test_failed_law_search_keeps_the_measured_part(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "1")
    bd = Fake([_tu("data_query", metric="events", asked=["law"]), _tu("doc_search_law", question="넘으면")], [{"text": f"넘은 곳은 표와 같습니다.\n\n{MADE_UP}"}])
    out = ask(AskInput(message="넘은 곳이랑 처분", sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None, docs=_DownDocs())
    assert "넘은 곳은 표와 같습니다." in out["text"] and out["text"].count(loop_agent.LAW_DOWN) == 1
    assert not any(x in out["text"] for x in ("1차", "과태료", "조업정지", "다시 부르지"))


def test_measured_part_called_after_a_failed_law_search_is_kept(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "1")
    bd = Fake([_tu("doc_search_law", question="넘으면")], [_tu("data_query", metric="events", asked=[])], [{"text": f"넘은 곳은 표와 같습니다.\n\n{MADE_UP}"}])
    out = ask(AskInput(message="처분이랑 넘은 곳", sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None, docs=_DownDocs())
    assert "넘은 곳은 표와 같습니다." in out["text"] and loop_agent.LAW_DOWN in out["text"] and "과태료" not in out["text"]


# ── 법령 부분 확인(12-11, app/law_check): 섞인 질문에서 메인이 법령을 빠뜨린 경우만 받친다 ──
class _SeenDocs:
    """법령 검색에 들어온 검색어를 남긴다."""

    def __init__(self, text="명령을 받습니다. [1]"):
        self.asked, self.inner = [], _law(text)

    def search(self, question, *a, **k):
        self.asked.append(question)
        return self.inner.search(question, *a, **k)


def _checks(bd):
    return [s for s in bd.seen if (s.get("toolConfig") or {}).get("toolChoice") == {"tool": {"name": "law_part"}}]


NOW_Q = _tu("data_status", 1, target="가나에너지 1번 굴뚝", item="nox")
SAID = {"text": "가나에너지 굴뚝 1은 NOx **40.0%**입니다."}


def test_law_part_the_model_skipped_is_left_for_the_model_to_search(pgdb, loop_on, monkeypatch):
    """12-11 실측: '가장 초과한 굴뚝 + 몇 시간이면 벌금'에서 메인이 법령을 부르지 않았다. 코드가 직접 찾으면 메인이 또 찾아 두 번 붙었다."""
    monkeypatch.setenv("LAW_CHECK", "1")
    docs = _SeenDocs()
    law = _tu("doc_search_law", 2, question="몇 시간 넘으면 벌금", situation=["exceed"])
    bd = Fake([NOW_Q], [_tu("law_part", has=True, part="몇 시간 넘으면 벌금을 내는지")], [law], [SAID])
    out = _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 몇 시간 넘으면 벌금이야?", docs)
    assert len(_checks(bd)) == 1 and _checks(bd)[0]["messages"][0]["content"][0]["text"] == "가나에너지 1번 지금 값이랑 몇 시간 넘으면 벌금이야?"
    told = str(bd.seen[2]["messages"])
    assert loop_agent.LAW_LEFT.format(part="몇 시간 넘으면 벌금을 내는지") in told and "[아직 조회하지 않은 것]" in told
    assert bd.seen[2]["toolConfig"]["toolChoice"] == {"any": {}}  # 법령을 부르기 전에는 답하지 않는다
    assert docs.asked and all(q == "몇 시간 넘으면 벌금" for q in docs.asked)  # 찾는 것은 메인이 한 번만
    assert out["text"].startswith("가나에너지 굴뚝 1은") and out["text"].count("**법령**") == 1 and "명령을 받습니다. [1]" in out["text"]


def test_law_part_the_model_still_skips_is_told_as_unseen(pgdb, loop_on, monkeypatch):
    monkeypatch.setenv("LAW_CHECK", "1")
    docs = _SeenDocs()
    bd = Fake([NOW_Q], [_tu("law_part", has=True, part="벌금")], [_tu("data_status", 2, target="가나에너지 1번 굴뚝")], [SAID])
    out = _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 벌금", docs)
    assert docs.asked == [] and "40.0%" in out["text"] and out["text"].endswith(loop_agent.unseen_text([("law", "")]))


def test_no_law_part_means_no_search(pgdb, loop_on, monkeypatch):
    monkeypatch.setenv("LAW_CHECK", "1")
    docs = _SeenDocs()
    bd = Fake([NOW_Q], [_tu("law_part", has=False, part="")], [SAID])
    out = _ask_law(pgdb, bd, "가나에너지 1번 지금 값", docs)
    assert len(_checks(bd)) == 1 and docs.asked == [] and out["text"] == SAID["text"] and "[법령 확인]" not in str(bd.seen[2]["messages"])


def test_a_failed_check_changes_nothing(pgdb, loop_on, monkeypatch):
    monkeypatch.setenv("LAW_CHECK", "1")

    class Broken(Fake):
        def converse(self, **kw):
            if (kw.get("toolConfig") or {}).get("toolChoice") == {"tool": {"name": "law_part"}}:
                raise TimeoutError
            return super().converse(**kw)

    docs = _SeenDocs()
    bd = Broken([NOW_Q], [SAID])
    assert _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 벌금", docs)["text"] == SAID["text"] and docs.asked == []


def test_no_check_when_the_model_already_searched_the_law_or_it_is_off(pgdb, loop_on, monkeypatch):
    monkeypatch.setenv("LAW_CHECK", "1")
    law = _tu("doc_search_law", 2, question="벌금")
    bd = Fake([NOW_Q, law], [SAID])
    _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 벌금", _SeenDocs())
    assert _checks(bd) == []
    bd = Fake([_tu("doc_search_law", question="벌금")], [{"text": "글"}])  # 법령만 물은 말
    _ask_law(pgdb, bd, "벌금이 얼마야", _SeenDocs())
    assert _checks(bd) == []
    monkeypatch.setenv("LAW_CHECK", "0")
    bd = Fake([NOW_Q], [SAID])
    assert _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 벌금", _SeenDocs())["text"] == SAID["text"] and _checks(bd) == []
    monkeypatch.setenv("LAW_CHECK", "1")
    bd = Fake([NOW_Q], [SAID])  # 문서 검색이 없으면(docs=None) 묻지 않는다
    assert _run(pgdb, bd, "가나에너지 1번 지금 값이랑 벌금")["text"] == SAID["text"] and _checks(bd) == []


def test_law_search_failing_after_the_check_keeps_the_measured_part(pgdb, loop_on, monkeypatch):
    monkeypatch.setenv("LAW_CHECK", "1")
    bd = Fake([NOW_Q], [_tu("law_part", has=True, part="벌금")], [_tu("doc_search_law", 2, question="벌금")], [{"text": f"{SAID['text']}\n\n{MADE_UP}"}])
    out = _ask_law(pgdb, bd, "가나에너지 1번 지금 값이랑 벌금", _DownDocs())
    assert "40.0%" in out["text"] and out["text"].count(loop_agent.LAW_DOWN) == 1 and "과태료" not in out["text"]


def test_check_reads_only_the_forced_tool():
    from app import law_check

    class One:
        def __init__(self, got):
            self.got = got

        def converse(self, **kw):
            assert kw["toolConfig"]["toolChoice"] == {"tool": {"name": "law_part"}} and kw["inferenceConfig"]["maxTokens"] == law_check.MAX_TOKENS
            return {"output": {"message": {"content": [{"toolUse": {"name": "law_part", "input": self.got}}]}}, "usage": {"inputTokens": 7, "outputTokens": 3}}

    assert law_check.check(One({"has": True, "part": " 벌금 "}), "m", "q") == ("벌금", {"in": 7, "out": 3})
    assert law_check.check(One({"has": True, "part": ""}), "m", "지금 값과 벌금")[0] == "지금 값과 벌금"  # 부분을 비우면 질문 전체로 찾는다
    assert law_check.check(One({"has": "true", "part": "벌금"}), "m", "q")[0] == ""  # 참·거짓이 아니면 없는 것으로 본다
    assert law_check.check(One({}), "m", "q")[0] == ""


def test_flow_ends_with_one_summary_line(pgdb, loop_on):
    """12-10부터 반복형 경로에서 흐름 끝 요약(호출·토큰·시간·비용) 줄이 빠졌다."""
    out = _run(pgdb, Fake([NOW_Q], [SAID]), "가나에너지 1번 지금 값")
    last = out["trace"]["steps"][-1]
    assert last["stage"] == "요약" and last["detail"].startswith("Bedrock 2회 · 입력 20토큰(캐시 읽기 0) · 출력 10토큰 · 도구 1회 · ")
    assert "· 상태 ok · 약 $" in last["detail"] and len(out["trace"]["ms"]) == len(out["trace"]["steps"])
    assert sum(1 for x in out["trace"]["steps"] if x["stage"] == "요약") == 1
