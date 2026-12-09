"""여러 질문·단계 연결(app/parts.py, 12-09). 특정 질문을 통과시키려는 것이 아니라 구조를 본다:
1) 모아서 → 거르고 → 리포트(앞 결과 전체를 다음 단계 대상으로), 2) 가운데 질문만 번호 폼, 나머지는 답,
3) 폼에 기대는 단계는 남겨 두었다가 폼 값으로 이어 실행(LLM 없이), 4) 못 한 질문은 번호와 이유.
"""

from __future__ import annotations

import pytest

from app.parts import Parts, continue_parts
from app.tools.plan_call import Ctx, run_tool
from app.tools.render import render
from tests.conftest import NOW
from tests.test_orch import OrchBedrock, run, tu

ROUTE = [[tu("route", d=["data"])]]


@pytest.fixture()
def orch_on(monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "1")


def call(name, i, **args):
    return {"toolUse": {"toolUseId": f"{name}{i}", "name": name, "input": args}}


def test_numbers_come_from_call_order_and_a_chained_step_keeps_its_parts_number():
    pp = Parts()
    calls = [{"id": "a", "tool": "data", "args": {}}, {"id": "b", "tool": "data", "args": {"from_step": 1}}, {"id": "c", "tool": "data", "args": {}}]
    pp.take(calls)
    assert [pp.part_of(c["id"]) for c in calls] == [1, 1, 2] and pp.from_of("b") == 1 and "from_step" not in calls[1]["args"]


def test_collect_then_filter_then_report_runs_as_one_question(pgdb, orch_on):
    steps = [call("data", 1, metric="exceed", agg="any", by="site", date_from="2026-11-11", date_to="2026-11-11"),  # 그날 초과 굴뚝이 있던 사업장
             call("data", 2, metric="stacks", by="site", at_least=2, from_step=1),  # 그중 굴뚝 2개 이상
             call("report", 3, kind="date", date="2026-11-11", from_step=2)]  # 그 사업장들의 리포트
    out = run(pgdb, OrchBedrock(route=ROUTE, data=[steps]), "그날 초과한 굴뚝 있던 사업장 중 굴뚝 2개 이상인 곳 리포트")
    assert [r["tool"] for r in out["results"]] == ["data", "signal_groups", "period_report"], out["text"]
    assert out["results"][0]["rows"][0]["v"] == 1 and len(out["results"][0]["rows"]) == 1  # 초과가 있던 사업장만(0인 곳은 다음 단계 대상이 아니다)
    rep = out["results"][-1]
    assert rep["summary"]["sections"]["overview"]["target"] == "앞 단계 사업장 1곳" and {r["site_name"] for r in rep["rows"]} == {"가나에너지(주)"}
    steps_log = [s["detail"] for s in out["trace"]["steps"] if s["stage"] == "단계 연결"]
    assert len(steps_log) == 2 and out["text"].startswith("① ")


def test_a_middle_question_asks_with_a_numbered_form_and_the_others_are_answered(pgdb, orch_on):
    steps = [call("data", 1, metric="exceed", agg="any", date_from="2026-11-11", date_to="2026-11-11"),
             call("request_form", 2, card="value", known={"pollutant": "nox"}),  # 대상을 모름
             call("data", 3, metric="grade", grade="위험", or_above=True, period="latest")]
    out = run(pgdb, OrchBedrock(route=ROUTE, data=[steps]), "어제 초과한 곳, 그 굴뚝 지금 값, 지금 위험한 곳")
    assert out["status"] == "form" and [f["part"] for f in out["forms"]] == [2] and out["forms"][0]["label"] == "②"
    assert [p["status"] for p in out["parts"]] == ["ok", "asked", "ok"]
    assert out["text"].startswith("① ") and "② 아래 폼 ②에서" in out["text"] and "③ " in out["text"]


def test_a_step_waiting_on_a_form_is_kept_and_continues_without_the_model(pgdb, orch_on):
    steps = [call("request_form", 1, card="site_info"),  # 어느 사업장인지 모름
             call("report", 2, kind="date", date="2026-11-11", from_step=1)]  # 그 사업장 리포트(폼을 기다림)
    out = run(pgdb, OrchBedrock(route=ROUTE, data=[steps]), "그 사업장 정보랑 그 사업장 리포트")
    w = out["pending"][0]
    assert out["status"] == "form" and len(out["pending"]) == 1 and (w["part"], w["tool"], w["from_part"], w["args"]["date"]) == (1, "report", 1, "2026-11-11")
    assert "폼 ①을(를) 채우면 이어서 답합니다" in out["text"]
    ctx = Ctx(pgdb, NOW, [])
    filled = [{"part": 1, "plan": {"card": "site_view", "args": {"scope": "site_named", "name": "가나에너지(주)", "period": "yesterday"}}}]
    from app.tools.card_runner import run_card

    got = continue_parts(filled, out["pending"], run_plan=lambda p: run_card(p, ctx=lambda: ctx)[0], run_tool=lambda t, a: run_tool(t, a, ctx), render_fn=render)
    assert got["status"] == "ok" and [r["tool"] for r in got["results"]] == ["site_stacks", "period_report"] and got["text"].startswith("① ")


def test_failed_parts_say_which_and_why_and_same_reasons_are_grouped(pgdb):
    from tests.test_chat import FakeBedrock, use
    from tests.test_chat import run as run1
    from tests.test_prod_1204 import ATT

    out = run1(pgdb, FakeBedrock(use(("attention", ATT), ("cannot", {"why": "sum"}), ("cannot", {"why": "sum"}))), "어제 초과한 곳이랑 농도 합계 두 개")
    assert out["status"] == "partial" and "②③ 못 했습니다: 합계는" in out["text"] and [p["status"] for p in out["parts"]] == ["ok", "failed", "failed"]


def test_a_screen_that_knows_only_one_form_still_gets_the_first_one(pgdb, orch_on):
    """운영 화면(web-v3)은 form·pick 칸 하나만 읽는다(12-09 배포 점검): 번호 폼이 있어도 첫 폼은 예전 칸에."""
    steps = [call("data", 1, metric="exceed", agg="any", date_from="2026-11-11", date_to="2026-11-11"), call("request_form", 2, card="value", known={"pollutant": "nox"})]
    out = run(pgdb, OrchBedrock(route=ROUTE, data=[steps]), "어제 초과한 곳이랑 그 굴뚝 지금 값")
    assert out["status"] == "form" and out["form"]["card"] == "value" and len(out["forms"]) == 1
