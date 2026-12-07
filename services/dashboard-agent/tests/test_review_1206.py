"""감중 님 12-06 시험 기록(배포판)과 12-07 '포스코 후보를 고르면 답이 안 나옴'의 회귀 시험. 모델 없이 코드만 본다.

- 질문 3: 굴뚝 하나의 '1시간 뒤 넘을까'를 forecast로 부르면 굴뚝 범위를 받지 않아 사과 / 비었을 때 판단 보류를 '없습니다'로 말함
- 질문 1: 지역 이름 + 값 조회(범위가 지역이거나 비었음) → 사과
- 질문 11: 최근 24시간 최댓값이 비면 '가장 최근 값은 … 계산하지 못했습니다'
- 배출량 질문에 농도 순위로 말없이 답함
- 사업장 이름 범위로 값 조회 → 사업장 후보 → 고르면 '이 카드가 받지 않는 칸입니다: name'
"""

from __future__ import annotations

import pytest

from app.chat import EMISSION_NOTE
from app.tools.card_runner import run_card
from app.tools.core import PsycopgDb
from app.tools.plan_call import Ctx
from app.tools.render import render
from tests.conftest import NOW, stack_key
from tests.test_decisions import _seed
from tests.test_orch import OrchBedrock, q, run, tu

DATA = [[tu("route", d=["data"])]]


@pytest.fixture()
def orch_on(monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "1")


@pytest.fixture(autouse=True)
def _clean_ml(request):
    yield
    if "pgdb" in request.fixturenames:
        for table in ("ml.explanation", "ml.prediction", "ml.decision", "ml.alert_sent", "ml.run"):
            request.getfixturevalue("pgdb").conn.execute(f"DELETE FROM {table}")


def _click(pgdb, plan, option_id):
    plan = {**plan, "args": {**plan["args"], "target": option_id}}  # 화면 pickTarget과 같다(smokestack-guard-web-v2 chatStore.ts)
    res, _ = run_card(plan, ctx=lambda: Ctx(PsycopgDb(pgdb.conn), NOW, []), docs=None, guardrail=lambda: None)
    return res, plan


def test_site_candidate_click_runs_the_card(pgdb, orch_on):
    c = q("value", scope="site_named", name="가나")
    out = run(pgdb, OrchBedrock(route=DATA, data=[[c], [c]]), "가나 굴뚝 보여줘")
    assert out["status"] == "needs_input" and out["pick"]["plan"]["args"]["scope"] == "stack_named"
    res, plan = _click(pgdb, out["pick"]["plan"], "S1")  # 사업장을 고르면 카드가 굴뚝을 묻는다
    assert res.status == "needs_input" and [o["id"] for o in res.needs["options"]] == ["S1:1", "S1:2"]
    res, _ = _click(pgdb, plan, "S1:1")
    assert res.status == "ok" and "가나에너지(주) 굴뚝 1" in render(res)


def test_trend_site_candidate_click_too(pgdb, orch_on):
    c = q("trend", scope="site_named", name="가나")
    out = run(pgdb, OrchBedrock(route=DATA, data=[[c], [c]]), "가나 굴뚝 추이")
    res, _ = _click(pgdb, out["pick"]["plan"], "S1")
    assert res.status == "needs_input"


def test_one_stack_forecast_becomes_decision_status(pgdb, orch_on):
    _seed(pgdb)
    c = q("forecast", scope="stack_named", name="가나에너지(주) 2번", pollutant="nox", top_n=5)
    out = run(pgdb, OrchBedrock(decision=[[c], [c]]), "가나에너지 굴뚝 2 NOx, 지금 1시간 뒤 90% 넘을 가능성 알려줘")
    assert out["status"] == "ok" and out["plan"]["card"] == "decision_status"
    assert "판단 보류 — 측정 상태 이상" in out["text"] and "죄송" not in out["text"]


def test_empty_forecast_says_hold_not_none(pgdb):
    from tests.test_decisions import call

    _seed(pgdb, rows=[("S1", "2", "nox", "판단 보류", "status_not_ok", None, None, None)])
    r = call(pgdb, "forecast", {"scope": "site_named", "name": "가나에너지", "pollutant": "nox"})
    assert r.status == "empty" and r.summary["n_hold"] == 1
    assert "모두 판단 보류" in render(r) and "굴뚝이 없습니다" not in render(r)
    r = call(pgdb, "forecast", {"scope": "site_named", "name": "마바제철", "pollutant": "nox"})  # 판정이 하나도 없는 사업장
    assert "AI 판정 결과가 없습니다" in render(r)


def test_value_with_region_asks_target_instead_of_apology(pgdb, orch_on):
    for args in ({"scope": "region", "region": "화성"}, {}):
        c = q("value", pollutant="nox", date_from="2026-11-11", time_from="03:00", time_to="03:30", **args)
        out = run(pgdb, OrchBedrock(data=[[c], [c]]), "[화성 시설] 11/11 3시 NOx 농도 알려줘")
        assert out["status"] == "form" and out["form"]["card"] == "value", out["text"]
        assert out["form"]["args"].get("pollutant") == "nox" and out["form"]["missing"] == ["name"]


def test_value_without_scope_but_name_uses_the_name(pgdb, orch_on):
    c = q("value", name="가나에너지(주) 1번", pollutant="nox")
    out = run(pgdb, OrchBedrock(data=[[c], [c]]), "가나에너지 굴뚝 1 NOx 농도 알려줘")
    assert out["status"] == "ok" and "가나에너지(주) 굴뚝 1" in out["text"]


def test_empty_max_says_max_not_latest(pgdb, orch_on):
    key = stack_key("S2", "1")
    pgdb.conn.execute("UPDATE obs.measurement_30m SET value=NULL, limit_value=NULL, ratio_pct=NULL, status_code=1 WHERE stack_key=%s AND item='nox' AND measured_at >= '2026-11-12 00:00'", (key,))  # 11-11은 원래 하루 종일 미수신
    try:
        c = q("value", scope="stack_named", name="다라화학㈜ 1번", pollutant="nox", measure="max")
        out = run(pgdb, OrchBedrock(data=[[c], [c]]), "다라화학 굴뚝 1 NOx 최대값은?")
        assert "최근 24시간은 정상 숫자 관측이 없어 최댓값을 계산하지 못했습니다" in out["text"]
        assert "가장 최근 값" not in out["text"]
    finally:
        pgdb.conn.execute("UPDATE obs.measurement_30m SET value=30, limit_value=50, ratio_pct=60, status_code=0 WHERE stack_key=%s AND item='nox' AND measured_at >= '2026-11-12 00:00'", (key,))


def test_emission_question_says_it_answered_with_concentration(pgdb, orch_on):
    c = q("rank", scope="national", pollutant="sox", top_n=3)
    out = run(pgdb, OrchBedrock(data=[[c], [c]]), "SOx 배출량이 가장 높은 3곳")
    assert out["status"] == "ok" and EMISSION_NOTE in out["text"]
    out = run(pgdb, OrchBedrock(data=[[c], [c]]), "SOx 농도가 가장 높은 3곳")
    assert EMISSION_NOTE not in out["text"]
