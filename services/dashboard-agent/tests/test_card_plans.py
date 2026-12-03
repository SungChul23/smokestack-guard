"""화면의 준비된 카드가 실제로 보내는 요청 계획(tests/fixtures/card_plans.json)을 전부 실행한다.

파일은 scripts/gen_card_doc.py가 카탈로그(app/catalog/cards.json)에서 만들고, 화면 저장소(web-v2)의
src/agent/cards/card_plans.json과 같아야 한다(화면 시험 planContract.test.ts가 같은 파일을 만든다).

확인하는 것:
- 계획마다 카탈로그 검사를 통과하고 엔진(db·law_fixed·law_search)이 정해진다.
- DB 카드는 실제 시험 DB에서 오류 없이 끝난다(값이 비는 것은 괜찮다).
- 이 길(/agent/card)은 모델 클라이언트를 받지 않는다. law_search만 문서 검색 안에서 요약 모델을 쓴다.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.db import get_conn
from app.docs_search import DocAnswer
from app.main import app, get_bedrock, get_docs
from app.tools import catalog as C
from app.tools.card_runner import run_card
from app.tools.plan_call import Ctx
from tests.conftest import NOW

FIXTURE = Path(__file__).parent / "fixtures" / "card_plans.json"
PLANS = json.loads(FIXTURE.read_text(encoding="utf-8")) if FIXTURE.exists() else []
ENGINE = {p["card"]: C.prepare(p).engine for p in PLANS}
DB_PLANS = [p for p in PLANS if ENGINE[p["card"]] == "db"]
LAW_PLANS = [p for p in PLANS if ENGINE[p["card"]] != "db"]


def test_the_plan_file_covers_every_ready_card():
    ready = {c["id"] for c in C.load().cards.values() if c["readiness"] == "ready"}
    assert {p["card"] for p in PLANS} == ready, "card_plans.json이 카탈로그와 다릅니다(scripts/sync_catalog.sh로 다시 만든다)"
    assert DB_PLANS and LAW_PLANS
    assert {p.get("version") for p in PLANS} == {C.load().version}


@pytest.mark.parametrize("plan", PLANS, ids=lambda p: p["card"])
def test_every_plan_passes_the_catalog_check(plan):
    prep = C.prepare(plan)
    assert prep.status == "ok" and prep.tool, (plan, prep.notices)


@pytest.mark.parametrize("plan", DB_PLANS, ids=lambda p: p["card"])
def test_the_form_plan_runs_without_a_model(plan, pgdb):
    r, prep = run_card(plan, ctx=lambda: Ctx(pgdb, NOW, ["S1"]))
    assert r.status in ("ok", "empty", "needs_input"), f"{plan['card']} → {prep.tool}: {r.status} {r.notices}"


class _NoModel:
    def converse(self, **_kw):
        raise AssertionError("카드 경로에서 모델을 불렀습니다")


class _Docs:
    def search(self, query, pollutant=None, question=""):
        return DocAnswer(status="ok", summary="요약 [1].", rows=[{"n": 1, "source": "자료", "pages": "1", "excerpt": "…"}], context="…", n_hits=1)


@pytest.mark.parametrize("plan", LAW_PLANS, ids=lambda p: p["card"])
def test_law_card_plans_run_through_the_card_route_without_the_chat_model(plan, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    app.dependency_overrides[get_conn] = lambda: None  # 법령 카드는 DB를 열지 않는다
    app.dependency_overrides[get_docs] = lambda: _Docs()
    app.dependency_overrides[get_bedrock] = lambda: _NoModel()
    try:
        body = TestClient(app).post("/agent/card", json={"plan": plan}).json()
    finally:
        app.dependency_overrides.clear()
    assert body["result"]["status"] == "ok", body
    assert body["engine"] == ENGINE[plan["card"]] and body["catalog_version"] == C.load().version


def test_the_card_route_does_not_take_the_model_client():
    assert "bedrock" not in inspect.signature(main.run_card).parameters  # 자유 입력(ask_agent)만 모델 클라이언트를 받는다
    assert "bedrock" in inspect.signature(main.ask_agent).parameters
