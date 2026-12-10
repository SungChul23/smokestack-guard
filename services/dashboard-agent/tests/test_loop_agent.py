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
FIXED_MAX = 10300  # 시스템 + 도구 정의 글자 수


def test_what_the_model_sees_is_detailed_but_bounded():
    specs = [s["toolSpec"] for s in loop_tools.tool_specs()]
    assert len(loop_agent.SYSTEM) <= SYSTEM_MAX and len(specs) == TOOLS_COUNT
    for t in specs:
        d = t["description"]
        assert DESC_MIN <= len(d) <= DESC_MAX and d.count("다. ") + d.count("다.\n") >= 3 and "예: " in d, t["name"]  # 서너 문장 이상 + 예시
        for k, v in t["inputSchema"]["json"]["properties"].items():
            assert v.get("description"), f"{t['name']}.{k}"
    assert len(loop_agent.SYSTEM) + len(json.dumps(specs, ensure_ascii=False)) <= FIXED_MAX


def test_examples_in_descriptions_are_valid_calls():
    import re

    for name, desc, _p, _r in loop_tools.TOOLS:
        found = re.findall(r"\{[^{}]*\}", desc)
        assert found, name
        for ex in found:
            loop_tools.inner_calls(name, json.loads(ex))


def one(name, **a):
    got = loop_tools.inner_calls(name, a)
    assert len(got) == 1
    return got[0]


def test_calls_map_to_existing_queries():
    assert one("data_status", target="가나에너지 1번 굴뚝", item="sox") == ("now_status", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "sox"})
    tool, a = one("data_query", metric="latest_ratio", stage="경고 이상")
    assert tool == "compose" and a == {"scope": "national", "items": list(ALL_ITEMS), "metric": "ratio", "agg": "latest", "by": "stack", "period": "latest", "grade": "경고", "or_above": True}
    assert one("data_query", metric="max_ratio", target="가나에너지", by="time")[1]["items"] == ["nox"]  # 흐름은 물질을 섞지 않는다
    assert one("make_report", period="week") == ("report", {"scope": "national", "kind": "weekly"})
    assert one("make_report", date_from="2026-11-10", date_to="2026-11-11", region="경기")[1]["kind"] == "range"
    assert one("doc_search_law", question="고장 신고 기한") == ("search_law", {"query": "고장 신고 기한"})
    assert [a["pollutant"] for _t, a in loop_tools.inner_calls("ai_prediction", {})] == ["nox", "sox"]
    assert one("data_status")[1]["name"] == ""  # 대상 없음 → 폼


@pytest.mark.parametrize("name,a,why", [
    ("rank", {}, "없는 도구"),
    ("data_query", {}, "metric"),
    ("data_query", {"metric": "latest_ratio", "pollutant": "nox"}, "쓸 수 있는 칸"),
    ("data_query", {"metric": "latest_ratio", "item": "voc"}, "쓸 수 있는 값"),
    ("data_query", {"metric": "latest_ratio", "target": "가나", "region": "경기"}, "하나만"),
    ("data_query", {"metric": "latest_ratio", "by": "time"}, "avg_ratio"),
    ("data_query", {"metric": "exceed_count", "stage": "초과"}, "latest_ratio"),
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


class Fake:
    """정해 둔 응답을 차례로 돌려준다. 받은 메시지를 남긴다."""

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def converse(self, **kw):
        self.seen.append(kw)
        content = self.turns.pop(0)
        return {"output": {"message": {"role": "assistant", "content": content}}, "usage": {"inputTokens": 10, "outputTokens": 5}}


@pytest.fixture()
def loop_on(monkeypatch):
    monkeypatch.setenv("AGENT_LOOP", "1")


def _run(pgdb, bd, msg, **kw):
    return ask(AskInput(message=msg, sub="t", **kw), db=PsycopgDb(pgdb.conn), bedrock=bd, now=NOW, favorites=[], guardrail=None)


def test_model_sees_result_then_answers(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="exceed_count")], [{"text": "오늘 기준을 넘은 굴뚝은 위 표와 같습니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    assert len(bd.seen) == 2
    sent = bd.seen[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert '"status"' in sent and '"answer"' in sent and "현재까지" in json.loads(sent)["period"]  # 결과와 본 기간이 모델에게 간다
    assert out["status"] == "ok" and out["answer_by"] == "model" and out["results"]
    assert bd.seen[0]["system"][0]["text"] == loop_agent.SYSTEM


def test_made_up_number_falls_back_to_code_text(pgdb, loop_on):
    bd = Fake([_tu("data_query", metric="exceed_count")], [{"text": "넘은 굴뚝은 987개입니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    assert "987" not in out["text"] and any(s["stage"] == "답 검사" and "코드 문장" in s["detail"] for s in out["trace"]["steps"])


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
    bd = Fake([_tu("data_status", target="없는이름회사")], [{"text": "그 사업장은 85%입니다."}])
    out = _run(pgdb, bd, "없는이름회사 지금 어때")
    assert "85" not in out["text"] and "찾지 못했습니다" in out["text"]


def test_status_covers_every_measured_item_with_its_unit(pgdb, seven):  # noqa: F811
    r = call(pgdb, "now_status", {"scope": "site_named", "name": "가나에너지"})
    got = {(x["subject"][-1], x["item"]): (x["value"], x["unit"], x["grade"]) for x in r.rows}
    assert got[("2", "NOx")] == (46.0, "ppm", "위험") and got[("2", "먼지(TSP)")] == (10.0, "mg/Sm³", "정상") and got[("1", "HCl")] == (3.0, "ppm", "정상")
    r = call(pgdb, "now_status", {"scope": "site_named", "name": "사아정유"})  # 자료가 하나도 없는 곳을 정상이라 하지 않는다
    assert r.status == "empty" and "자료가 없는 굴뚝" in r.notices[0]


def ask_data(pgdb, **a):
    tool, args = one("data_query", **a)
    return call(pgdb, tool, args)


def test_query_without_an_item_sees_all_seven(pgdb, seven):  # noqa: F811
    r = ask_data(pgdb, metric="exceed_count", date_from="2026-11-11")
    assert {(x["g0"], x["g1"], x["v"], x["peak"]) for x in r.rows} == {("가나에너지(주) 굴뚝 1", "NOx", 2, 120.0), ("가나에너지(주) 굴뚝 1", "HCl", 2, 120.0)}
    assert r.summary["n_hit_stacks"] == 1 and r.summary["n_rows_total"] == 2  # 물질이 둘이어도 굴뚝은 한 곳
    r = ask_data(pgdb, metric="latest_ratio", item="dust")
    assert r.rows[0]["conc"] == "10 mg/Sm³" and r.rows[0]["v"] == 50.0
    r = ask_data(pgdb, metric="latest_value", target="가나에너지 2번 굴뚝")
    assert {x["g1"]: x["unit"] for x in r.rows} == {"NOx": "ppm", "SOx": "ppm", "먼지(TSP)": "mg/Sm³"}


def test_stage_filter_counts_and_missing(pgdb):
    r = ask_data(pgdb, metric="latest_ratio", stage="위험 이상")
    assert [x["g0"] for x in r.rows] == ["가나에너지(주) 굴뚝 2"] and r.rows[0]["grade"] == "위험"
    assert ask_data(pgdb, metric="latest_ratio", stage="초과").status == "empty"
    x = ask_data(pgdb, metric="stage_count").rows[0]
    assert (x["n_위험"], x["n_정상"], x["n_값 없음"], x["n_total"]) == (1, 3, 1, 5)  # 자료 없는 굴뚝은 정상이 아니다
    r = ask_data(pgdb, metric="missing_longest", date_from="2026-11-11", item="nox")
    assert (r.rows[0]["g0"], r.rows[0]["v"]) == ("다라화학㈜ 굴뚝 1", 48)
    r = ask_data(pgdb, metric="exceed_new", date_from="2026-11-11")
    assert [(x["g0"], x["at"].strftime("%H:%M")) for x in r.rows] == [("가나에너지(주) 굴뚝 1", "12:30")]


def test_exactly_100_is_an_exceedance(pgdb):
    """경계(12-10 결정): 정확히 100%도 초과(E 규칙·A 집계·화면과 같다). 기준을 0.6배로 가정하면 다라화학 60%가 정확히 100%가 된다."""
    base = {"scope": "national", "items": ["nox"], "metric": "ratio", "agg": "latest", "by": "stack", "period": "latest", "limit_scale": 0.6}
    assert {x["g0"]: x["grade"] for x in call(pgdb, "compose", base).rows}["다라화학㈜ 굴뚝 1"] == "초과"
    assert "다라화학㈜ 굴뚝 1" in {x["g0"] for x in call(pgdb, "compose", {**base, "grade": "초과"}).rows}


def test_time_flow_fits_the_table_and_keeps_the_latest(pgdb):
    for period in ("today", "h24", "h72", "week", "month"):
        r = ask_data(pgdb, metric="avg_ratio", by="time", target="가나에너지 1번 굴뚝", period=period)
        assert 1 < len(r.rows) <= 40, period
    assert r.rows[-1]["g0"] > r.rows[0]["g0"]


def test_every_metric_runs_for_every_grouping_it_allows(pgdb):
    from app.tools.render import render

    n = 0
    for metric in loop_tools.METRICS:
        for by in ("", *loop_tools.BY):
            for extra in ({}, {"item": "nox"}, {"target": "가나에너지"}, {"period": "yesterday"}, {"compare_to": "yesterday"}):
                try:
                    calls = loop_tools.inner_calls("data_query", {"metric": metric, "by": by, **extra})
                except loop_tools.BadCall:
                    continue
                for tool, a in calls:
                    r = call(pgdb, tool, a)
                    assert r.status in ("ok", "empty"), (metric, by, extra, r.notices)
                    assert render(r)
                    n += 1
    assert n > 250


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
