"""반복형 에이전트(12-09). 모델이 보는 글의 길이 한도와 반복 흐름. 모델은 가짜(정해 둔 응답 순서)."""

from __future__ import annotations

import pytest

from app import loop_agent
from app.chat import AskInput, ask
from app.tools.core import PsycopgDb
from tests.conftest import NOW

# 한도를 늘리려면 사람에게 먼저 묻는다(12-09 결정: 설명을 덧대 고치지 않는다)
SYSTEM_MAX = 400
DESC_MAX = 80
TOOLS_MAX = 9


def test_what_the_model_sees_stays_short():
    assert len(loop_agent.SYSTEM) <= SYSTEM_MAX
    specs = loop_agent.tool_specs()
    assert len(specs) <= TOOLS_MAX
    for s in specs:
        t = s["toolSpec"]
        assert len(t["description"]) <= DESC_MAX, t["name"]
        for k, v in t["inputSchema"]["json"]["properties"].items():
            assert "description" not in v, f"{t['name']}.{k}: 칸에는 이름과 허용 값만"


def test_inner_call_maps_names_and_scope():
    assert loop_agent.inner_call("now_values", {"target": "가나에너지 1번 굴뚝", "item": "sox"}) == (
        "value", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "sox", "period": "latest"})
    assert loop_agent.inner_call("rank", {"region": "경기"})[1] == {"scope": "region", "region": "경기"}
    assert loop_agent.inner_call("over", {})[1] == {"scope": "national"}
    assert loop_agent.inner_call("report", {"period": "week"}) == ("report", {"scope": "national", "kind": "weekly"})
    assert loop_agent.inner_call("law", {"question": "고장 신고 기한"}) == ("search_law", {"query": "고장 신고 기한"})
    assert loop_agent.inner_call("trend", {})[1] == {"scope": "stack_named", "name": ""}  # 대상 없음 → 폼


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
    bd = Fake([_tu("over")], [{"text": "오늘 기준을 넘은 굴뚝은 위 표와 같습니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    assert len(bd.seen) == 2
    sent = bd.seen[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert '"status"' in sent and '"answer"' in sent  # 결과가 모델에게 간다
    assert out["status"] == "ok" and out["answer_by"] == "model" and out["results"]
    assert bd.seen[0]["system"][0]["text"] == loop_agent.SYSTEM


def test_made_up_number_falls_back_to_code_text(pgdb, loop_on):
    bd = Fake([_tu("over")], [{"text": "넘은 굴뚝은 987개입니다."}])
    out = _run(pgdb, bd, "오늘 넘은 곳 있어?")
    assert "987" not in out["text"] and any(s["stage"] == "답 검사" and "코드 문장" in s["detail"] for s in out["trace"]["steps"])


def test_missing_target_asks_with_form(pgdb, loop_on):
    out = _run(pgdb, Fake([_tu("now_values")]), "지금 값 알려줘")
    assert out["status"] == "form" and out["form"]["missing"] == ["name"]


def test_chain_two_tools_across_turns(pgdb, loop_on):
    bd = Fake([_tu("rank", top_n=1)], [_tu("trend", 1, target="가나에너지 1번 굴뚝")], [{"text": "추이는 위와 같습니다."}])
    out = _run(pgdb, bd, "제일 높은 굴뚝 추이 보여줘")
    assert len(bd.seen) == 3 and len(out["results"]) == 2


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
    assert loop_agent.BACKGROUND["trend"] and loop_agent.BACKGROUND["decision_status"] != loop_agent.BACKGROUND["value"]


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
