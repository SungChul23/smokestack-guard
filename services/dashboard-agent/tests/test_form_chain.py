"""폼 체이닝(12-10): 여러 가지를 한 번에 물었는데 빠진 요소가 있으면 폼을 내고, 채우면 처음 질문의 남은 부분까지 답한다. 모델은 가짜."""

from __future__ import annotations

import pytest

from app.loop_agent import ASKING
from app.main import app, get_bedrock
from tests.test_conversation_store import api  # noqa: F401
from tests.test_loop_agent import Fake, _run, _tu, loop_on  # noqa: F401

EVENTS = _tu("data_query", 0, metric="events")
NO_TARGET = _tu("data_status", 1)
Q = "오늘 넘은 곳 있어? 그리고 그 굴뚝 지금 값이랑 추이도 알려줘"
FILL = {"card": "value", "args": {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "period": "latest"}}
TREND = _tu("data_query", 2, metric="avg_ratio", by="time", target="가나에너지(주) 굴뚝 1")


@pytest.fixture(params=["stored", "local"])
def chat(request, api, loop_on, monkeypatch):  # noqa: F811
    """운영(대화 기록)과 로컬(서버 메모리) 모두 같은 흐름이어야 한다."""
    if request.param == "local":
        monkeypatch.setenv("AGENT_CONVERSATION_STORE", "0")
    cid: list = [None]

    def post(path, body, bd):
        app.dependency_overrides[get_bedrock] = lambda: bd
        r = api[0].post(path, json={**body, **({"conversation_id": cid[0]} if cid[0] else {})})
        assert r.status_code == 200, r.text
        cid[0] = r.json().get("conversation_id") or cid[0]
        return r.json()

    post.stored, post.conn = request.param == "stored", api[2]
    return post


def ask(chat, bd, q=Q):
    return chat("/agent/ask", {"message": q}, bd)


def fill(chat, bd, plan=FILL, source="model"):
    return chat("/agent/card", {"plan": plan, "source": source, "summary": "최근 값"}, bd)


def test_answers_the_rest_and_asks_with_a_form(pgdb, loop_on):  # noqa: F811
    bd = Fake([EVENTS, NO_TARGET], [{"text": "오늘 넘은 곳은 표와 같습니다."}])
    out = _run(pgdb, bd, Q)
    assert out["status"] == "form" and out["form"]["missing"] == ["name"] and len(out["results"]) == 1
    assert out["text"].startswith("오늘 넘은 곳은 표와 같습니다.") and out["text"].endswith(out["form"]["message"])
    sent = [c["toolResult"]["content"][0]["text"] for c in bd.seen[1]["messages"][-1]["content"]]
    assert '"status"' in sent[0] and sent[1] == ASKING




def test_only_a_missing_target_costs_one_call(pgdb, loop_on):  # noqa: F811
    bd = Fake([NO_TARGET])
    out = _run(pgdb, bd, "지금 값 알려줘")
    assert len(bd.seen) == 1 and out["status"] == "form" and out["text"] == out["form"]["message"]


# 실제 Haiku(12-10)는 빈 data_status가 아니라 no_lookup으로 되물었다. 그때의 이유(ask_back)를 둘로 나눴다
NEED = _tu("no_lookup", 5, reason="need_target", message="어느 굴뚝의 지금 값을 알고 싶으신가요? 사업장 이름이나 굴뚝 번호를 말씀해 주세요.")


@pytest.mark.parametrize("need", [NEED, _tu("no_lookup", 5, reason="need_target")])
def test_not_knowing_which_stack_always_opens_the_form(pgdb, loop_on, need):  # noqa: F811
    bd = Fake([need])
    out = _run(pgdb, bd, "이 굴뚝 지금 값")
    assert len(bd.seen) == 1 and out["status"] == "form" and out["form"]["card"] == "value" and out["form"]["missing"] == ["name"]
    assert out["text"] == out["form"]["message"]  # 모델이 쓴 되묻는 글은 쓰지 않는다
    bd = Fake([EVENTS, need], [{"text": "오늘 넘은 곳은 표와 같습니다."}])
    out = _run(pgdb, bd, Q)
    assert out["status"] == "form" and out["text"].startswith("오늘 넘은 곳은") and len(out["results"]) == 1


def test_unclear_words_are_asked_in_text(pgdb, loop_on):  # noqa: F811
    out = _run(pgdb, Fake([_tu("no_lookup", reason="unclear", message="어떤 것이 궁금하십니까?")]), "그거 있잖아")
    assert out["status"] == "ok" and not out.get("form") and out["text"] == "어떤 것이 궁금하십니까?"


def test_form_takes_a_whole_site(chat):
    ask(chat, Fake([NEED]), "특정 사업장의 전체 굴뚝과 지난 7일 추이를 보여줘")
    bd = Fake([{"text": "굴뚝 1은 NOx 40.0%이고 나머지는 표와 같습니다."}])
    out = fill(chat, bd, {"card": "value", "args": {**FILL["args"], "name": "가나에너지"}})
    assert out["text"] == "굴뚝 1은 NOx 40.0%이고 나머지는 표와 같습니다." and out["result"]["tool"] == "now_status"
    assert len({r["stack_key"] for r in out["result"]["rows"]}) > 1 and len({r["item"] for r in out["result"]["rows"]}) > 1  # 물질을 말하지 않았으면 모두


def test_unknown_name_asks_again_and_keeps_the_question(chat):
    ask(chat, Fake([NEED]), "이 굴뚝 지금 값")
    none = Fake()
    out = fill(chat, none, {"card": "value", "args": {**FILL["args"], "name": "없는이름공장"}})
    assert not none.seen and "찾지 못했습니다" in out["text"] and out["form"]["missing"] == ["name"]
    bd = Fake([{"text": "그 굴뚝은 NOx 40.0%입니다."}])
    out = fill(chat, bd)
    assert out["text"] == "그 굴뚝은 NOx 40.0%입니다." and "이 굴뚝 지금 값" in bd.seen[0]["messages"][-1]["content"][0]["text"]


def test_name_typed_in_the_chat_instead_of_the_form(chat):
    if not chat.stored:
        pytest.skip("로컬은 화면이 대화를 넘긴다")
    ask(chat, Fake([NEED]), "이 굴뚝 지금 값")
    bd = Fake([_tu("data_status", target="가나에너지 1번 굴뚝")], [{"text": "표와 같습니다."}])
    ask(chat, bd, "가나에너지 1번 굴뚝")
    seen = [m["content"][0]["text"] for m in bd.seen[0]["messages"][:2]]
    assert "이 굴뚝 지금 값" in seen[0] and "다음 말이 이름뿐이면" in seen[1]


def test_filling_the_form_finishes_the_first_question(chat):
    first = ask(chat, Fake([EVENTS, NO_TARGET], [{"text": "오늘 넘은 곳은 표와 같습니다."}]))
    assert first["form"] and "waiting" not in first and "answered" not in first
    bd = Fake([TREND], [{"text": "정한 굴뚝은 NOx 40.0%이고 추이는 표와 같습니다."}])
    out = fill(chat, bd)
    start = bd.seen[0]["messages"][0]["content"][0]["text"]
    assert Q in start and "이미 답한 것] 오늘 넘은 곳은 표와 같습니다." in start and "정한 대상] 가나에너지" in start and '"status": "ok"' in start
    assert bd.seen[0]["toolConfig"]["toolChoice"] == {"auto": {}}  # 이미 결과가 있어 도구를 강제하지 않는다
    assert out["text"] == "정한 굴뚝은 NOx 40.0%이고 추이는 표와 같습니다." and len(out["results"]) == 2 and not out["form"]
    stages = [s["stage"] for s in out["trace"]["steps"]]
    assert stages[0] == "폼 이어 답하기" and "모델 1" in stages and "_ledger" not in out
    if chat.stored:
        logs = chat.conn.execute("SELECT count(*) AS n FROM app.query_log WHERE route = 'ask' AND conversation_id = %s", [out["conversation_id"]]).fetchone()["n"]
        assert logs == 2  # 이어 답한 것도 모델을 쓴 질문으로 센다
    again = Fake()
    assert fill(chat, again)["text"] and not again.seen  # 다 답했으면 같은 카드는 모델 없이


def test_second_missing_element_is_asked_after_the_first(chat):
    ask(chat, Fake([NO_TARGET]))
    out = fill(chat, Fake([_tu("data_status", 3)], [{"text": "첫 굴뚝은 NOx 40.0%입니다."}]))
    assert out["form"] and out["text"].startswith("첫 굴뚝은 NOx 40.0%입니다.")
    bd = Fake([{"text": "둘째 굴뚝도 NOx 40.0%입니다."}])
    assert fill(chat, bd)["text"] == "둘째 굴뚝도 NOx 40.0%입니다."
    assert "이미 답한 것] 첫 굴뚝은 NOx 40.0%입니다." in bd.seen[0]["messages"][-1]["content"][0]["text"]


def test_candidates_after_the_form_still_finish_the_question(chat):
    ask(chat, Fake([NO_TARGET]))
    no_model = Fake()
    picked = fill(chat, no_model, {"card": "value", "args": {**FILL["args"], "name": "가나"}})
    assert picked["result"]["status"] == "needs_input" and not no_model.seen
    opt = picked["result"]["needs"]["options"][0]
    bd = Fake([{"text": "고른 굴뚝은 표와 같습니다."}])
    out = fill(chat, bd, {"card": "value", "args": {**FILL["args"], "name": "가나", "target": opt["id"]}}, source="pick")
    assert out["text"] == "고른 굴뚝은 표와 같습니다." and Q in bd.seen[0]["messages"][-1]["content"][0]["text"]
    assert len(bd.seen[0]["messages"]) == 1  # 폼·후보 턴은 앞 대화로 되풀이하지 않는다


def test_asking_something_else_drops_the_waiting_question(chat):
    ask(chat, Fake([NO_TARGET]))
    ask(chat, Fake([EVENTS], [{"text": "표와 같습니다."}]), "오늘 넘은 곳은?")
    bd = Fake()
    assert fill(chat, bd)["result"]["status"] == "ok" and not bd.seen


def test_other_cards_and_loop_off_never_call_the_model(chat, monkeypatch):
    ask(chat, Fake([NO_TARGET]))
    bd = Fake()
    assert fill(chat, bd, source="help")["result"]["status"] == "ok" and not bd.seen
    ask(chat, Fake([NO_TARGET]))
    monkeypatch.setenv("AGENT_LOOP", "0")
    assert fill(chat, bd)["result"]["status"] == "ok" and not bd.seen


def test_model_failure_keeps_the_looked_up_answer(chat):
    ask(chat, Fake([NO_TARGET]))

    class Down:
        def converse(self, **kw):
            raise TimeoutError

    out = fill(chat, Down())
    assert out["result"]["status"] == "ok" and "가나에너지" in out["text"]


def test_flow_shows_tools_and_conditions(pgdb, loop_on):  # noqa: F811
    out = _run(pgdb, Fake([EVENTS], [{"text": "표와 같습니다."}]), "오늘 넘은 곳 있어?")
    assert any(s["stage"] == "모델 1" and s["detail"].startswith("data_query(metric=events)") for s in out["trace"]["steps"])


def test_the_chosen_stack_is_never_left_out(chat):
    """폼으로 정한 굴뚝의 지금 값을 빠뜨리면 다시 쓰게 하고, 또 빠뜨리면 코드가 앞에 붙인다(12-10)."""
    ask(chat, Fake([NEED]), "이 굴뚝 지금 값")
    bd = Fake([{"text": "위반은 아닙니다."}], [{"text": "그 굴뚝은 NOx 40.0%입니다."}])
    assert fill(chat, bd)["text"] == "그 굴뚝은 NOx 40.0%입니다." and "지금 값을 아직 말하지 않았다" in bd.seen[1]["messages"][-1]["content"][0]["text"]
    ask(chat, Fake([NEED]), "이 굴뚝 지금 값")
    text = fill(chat, Fake([{"text": "위반은 아닙니다."}], [{"text": "위반은 아닙니다."}]))["text"]
    assert "40.0%" in text and text.endswith("위반은 아닙니다.")
