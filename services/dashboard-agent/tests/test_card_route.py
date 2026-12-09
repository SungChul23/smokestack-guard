"""POST /agent/card: 요청 계획을 받아 도구를 부르고 결과와 문장을 돌려준다(실제 SQL, 임시 DB)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db import get_conn
from app.main import app
from tests.conftest import NOW


@pytest.fixture
def client(pgdb, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.setenv("AGENT_FIXED_NOW", NOW.isoformat(timespec="minutes"))
    app.dependency_overrides[get_conn] = lambda: pgdb.conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_attention_returns_result_and_text(client):
    plan = {"card": "attention", "args": {"scope": "national", "pollutant": "nox", "condition": "exceed", "period": "yesterday"}}
    body = client.post("/agent/card", json={"plan": plan}).json()
    assert body["result"]["status"] == "ok" and body["result"]["rows"][0]["max_ratio_pct"] == 120.0
    assert "허용기준을 넘은 굴뚝은 1곳(사업장 1곳)입니다" in body["text"]
    assert body["result"]["meta"]["as_of"] == "2026-11-12T11:30"


def test_needs_input_carries_the_options_for_a_card(client):
    plan = {"card": "value", "args": {"scope": "stack_named", "name": "가나에너지", "pollutant": "nox", "period": "latest", "measure": "last"}}
    body = client.post("/agent/card", json={"plan": plan}).json()
    assert body["result"]["status"] == "needs_input"
    assert [o["id"] for o in body["result"]["needs"]["options"]] == ["S1:1", "S1:2"]


def test_unknown_arg_is_refused_before_any_query(client, pgdb):
    # 2026-12-01 리팩토링: 카탈로그 검사가 SQL 전에 막고, HTTP 422 대신 200 + result.status=error + 안내로 돌려준다(화면이 같은 자리에 보여 준다)
    plan = {"card": "rank", "args": {"scope": "national", "x": "1; DROP TABLE obs.measurement_30m"}}
    r = client.post("/agent/card", json={"plan": plan})
    body = r.json()
    assert r.status_code == 200 and body["result"]["status"] == "error"
    assert any("받지 않는 칸" in n for n in body["result"]["notices"]) and body["result"]["rows"] == []
    assert pgdb.conn.execute("SELECT to_regclass('obs.measurement_30m') IS NOT NULL AS ok").fetchone()["ok"]  # 표는 그대로다


def test_favorites_come_from_the_database_not_the_client(client, pgdb):
    pgdb.conn.execute("INSERT INTO app.user_favorite (user_sub, target) VALUES ('local-dev', 'S1')")
    plan = {"card": "attention", "args": {"scope": "favorites", "pollutant": "nox", "condition": "exceed", "period": "yesterday"}}
    body = client.post("/agent/card", json={"plan": plan}).json()
    assert body["result"]["title"].startswith("내 즐겨찾기") and len(body["result"]["rows"]) == 1


def test_db_off_is_a_503(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.delenv("DB_HOST", raising=False)
    r = TestClient(app).post("/agent/card", json={"plan": {"card": "find", "args": {"query": "가나"}}})
    assert r.status_code == 503
