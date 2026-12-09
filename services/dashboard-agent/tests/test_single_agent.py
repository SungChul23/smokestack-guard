"""하나짜리 Agent(12-06 기본): Supervisor 없이 Agent 하나가 데이터·판정·법령 도구를 다 본다. 영상 말만 코드가 따로, 고정 계획은 그대로."""

import pytest

from tests.test_orch import OrchBedrock, q, run, tu, who


@pytest.fixture()
def single(monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "0")


def test_one_agent_answers_without_a_supervisor_call(pgdb, single):
    bd = OrchBedrock(general=[[q("limit_status", condition="exceed", period="yesterday")]])
    out = run(pgdb, bd, "어제 초과한 굴뚝")
    assert who(bd) == ["general"] and out["orch"]["by"] == "single" and out["status"] == "ok"


def test_a_mixed_question_is_one_call_with_both_tools(pgdb, single):
    bd = OrchBedrock(general=[[q("limit_status", condition="exceed", period="yesterday"), tu("search_law", query="배출허용기준 초과 시 조치")]])
    out = run(pgdb, bd, "어제 초과한 굴뚝이랑 넘으면 해야 하는 조치")
    assert who(bd) == ["general"] and {r["tool"] for r in out["results"]} >= {"limit_status", "search_law"}


def test_the_one_agent_sees_the_law_document_list_and_every_tool(pgdb, single):
    from app.orch.prompts import AGENTS

    rules, tools = AGENTS["general"]
    names = [t["toolSpec"]["name"] for t in tools]
    assert "[문서 목록]" in rules and "search_law" in names and "pass" not in names
    assert {"data", "why", "info"} <= set(names)  # 12-09: 측정 자료는 data 하나, 판정만 q
    enum = next(t for t in tools if t["toolSpec"]["name"] == "q")["toolSpec"]["inputSchema"]["json"]["properties"]["tool"]["enum"]
    assert set(enum) == {"decision_status", "forecast"}


def test_video_words_still_go_to_the_fixed_sentence_and_the_whole_status_plan_stays(pgdb, single):
    from app.chat import CANNOT_TEXT

    out = run(pgdb, OrchBedrock(), "연기 영상 보여줘")
    assert out["text"] == CANNOT_TEXT["video"]
    out2 = run(pgdb, OrchBedrock(), "지금 괜찮아?")
    assert out2["orch"]["by"] == "fixed"


def test_ai_judgment_is_one_tool_for_one_stack_or_a_list(pgdb, single):
    bd = OrchBedrock(general=[[q("ai_judgment", name="가나에너지(주) 굴뚝 1", view="cause")]])
    out = run(pgdb, bd, "가나에너지 1번 왜 경고야")
    assert out["plan"]["card"] == "decision_status"
    bd2 = OrchBedrock(general=[[q("ai_judgment", scope="region", region="경기도", top_n=5)]])
    assert run(pgdb, bd2, "경기도 곧 넘을 곳")["plan"]["card"] == "forecast"
