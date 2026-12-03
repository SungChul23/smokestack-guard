"""법령 카드 7개의 폼 값 → 검색 요청 바꾸기, /agent/card의 법령 카드 길, 카드 이름 계약(화면 카탈로그와 서버가 어긋나지 않는지)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db import get_conn
from app.docs_search import DocAnswer
from app.main import app, get_docs
from app.tools.law_cards import ALLOWED, LawRequest, law_request


def test_each_law_card_turns_its_form_into_a_search_request():
    r = law_request("limits", {"pollutant": "nox", "topic": "보일러"})
    assert isinstance(r, LawRequest) and r.pollutant == "nox" and "보일러" in r.query and "질소산화물" in r.question
    assert law_request("limits", {}).pollutant == "nox"  # 물질을 비우면 기본값 NOx
    p = law_request("penalty", {"query": "측정기기 고장 방치", "times": "2"})
    assert "측정기기 고장 방치" in p.query and "2차 위반" in p.question
    assert "정도검사" in law_request("devices", {"subject": "precision"}).query
    assert "무효" in law_request("center_rule", {"subject": "invalid"}).query
    t = law_request("law_text", {"law": "decree", "ref": "별표 8", "view": "text"})
    assert t.query == "대기환경보전법 시행령 별표 8 원문" and "시행령" in t.question  # 문서를 지목하는 말이 들어간다
    assert "시행일" in law_request("law_text", {"law": "rule", "ref": "제32조", "view": "effective"}).query
    assert "표준산소농도" in law_request("term", {"query": "표준산소농도"}).query
    assert "정도검사" in law_request("law_faq", {"faq": "precision"}).question


@pytest.mark.parametrize(
    "card,args,msg",
    [
        ("penalty", {}, "어떤 위반"),
        ("term", {"query": "  "}, "용어"),
        ("law_text", {"law": "rule", "ref": ""}, "별표나 조"),
        ("law_text", {"law": "nope", "ref": "별표 1"}, "법령"),
        ("devices", {"subject": "x"}, "주제"),
        ("law_faq", {"faq": "x"}, "질문"),
        ("limits", {"pollutant": "zzz"}, "물질"),
        ("term", {"query": "뜻", "extra": 1}, "받지 않는 칸"),
    ],
)
def test_bad_form_values_come_back_as_a_sentence_not_a_search(card, args, msg):
    out = law_request(card, args)
    assert isinstance(out, str) and msg in out


class FakeDocs:
    def __init__(self):
        self.calls = []

    def search(self, query, pollutant=None, question=""):
        self.calls.append((query, pollutant, question))
        return DocAnswer(status="ok", summary="정도검사는 2년마다 받습니다 [1].", rows=[{"n": 1, "source": "시험검사법 시행규칙 별표 3", "pages": "3", "excerpt": "정도검사 …"}], context="정도검사 2년", n_hits=1)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    docs = FakeDocs()
    app.dependency_overrides[get_conn] = lambda: None  # 법령 카드는 DB를 읽지 않는다
    app.dependency_overrides[get_docs] = lambda: docs
    yield TestClient(app), docs
    app.dependency_overrides.clear()


def test_the_card_route_answers_a_law_card_from_the_document_search(client):
    c, docs = client
    body = c.post("/agent/card", json={"plan": {"card": "term", "args": {"query": "정도검사"}}}).json()
    assert body["result"]["status"] == "ok" and "정도검사" in body["text"]
    assert docs.calls and "정도검사" in docs.calls[0][0]


def test_a_law_card_with_a_bad_form_value_does_not_search(client):
    c, docs = client
    body = c.post("/agent/card", json={"plan": {"card": "penalty", "args": {}}}).json()
    assert body["result"]["status"] == "error" and "어떤 위반" in body["text"]
    assert docs.calls == []


def test_a_law_card_without_a_connected_search_says_so(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    app.dependency_overrides[get_conn] = lambda: None
    app.dependency_overrides[get_docs] = lambda: None
    try:
        body = TestClient(app).post("/agent/card", json={"plan": {"card": "term", "args": {"query": "표준산소농도"}}}).json()
    finally:
        app.dependency_overrides.clear()
    assert body["result"]["status"] == "unsupported" and "연결되지" in body["text"]


# ── 카드 이름 계약: 카탈로그(app/catalog/cards.json, 화면은 그 복사본)의 법령 카드가 서버 법령 도구와 맞는다 ───────────
# (예전에는 화면 catalog.ts를 정규식으로 읽었다. 2026-12-01 리팩토링으로 원본이 서버 JSON이 되어 그것을 읽는다.
#  준비된 카드마다 실행 길이 있는지는 tests/test_catalog.py, 실제 실행은 test_card_plans.py·test_card_sql_sweep.py가 본다.)
def test_every_law_tool_is_reachable_from_a_ready_card_and_law_cards_use_only_law_tools():
    from app.tools import catalog as C

    cat = C.load()
    law_cards = [c for c in cat.cards.values() if c["readiness"] == "ready" and c.get("engine") in ("law_fixed", "law_search")]
    tools = set()
    for c in law_cards:
        tools.add(c["tool"])
        tools |= {hit["tool"] for hit in (c.get("route") or {}).get("to", {}).values()}
    assert tools <= set(ALLOWED), f"법령 엔진 카드가 법령 도구가 아닌 것을 부름: {sorted(tools - set(ALLOWED))}"
    assert set(ALLOWED) <= tools, f"어느 카드로도 부를 수 없는 법령 도구: {sorted(set(ALLOWED) - tools)}"
