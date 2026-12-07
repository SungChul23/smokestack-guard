"""card_runner: 엔진별로 맞는 길로 가는지(DB·모델 없이 바꿔 끼워 확인)."""

from __future__ import annotations

import sys
import types

from app.tools import card_runner
from app.tools.core import ToolResult


def _stub_chat(monkeypatch, calls):
    mod = types.ModuleType("app.chat")
    mod.run_law_card = lambda tool, args, docs, guardrail: calls.append(("law", tool, args, guardrail)) or ToolResult("search_law", "ok")
    monkeypatch.setitem(sys.modules, "app.chat", mod)


def test_db_card_builds_ctx_and_calls_tool(monkeypatch):
    calls = []
    monkeypatch.setattr(card_runner, "run_tool", lambda tool, args, ctx: calls.append(("db", tool, args, ctx)) or ToolResult(tool, "ok"))
    res, p = card_runner.run_card({"card": "value", "args": {"scope": "stack_selected", "target": "S1:1", "measure": "margin", "period": "latest"}}, ctx=lambda: "CTX")
    assert res.status == "ok" and p.engine == "db"
    assert calls == [("db", "margin", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox", "period": "latest"}, "CTX")]


def test_fixed_law_card_needs_no_db_no_guardrail(monkeypatch):
    calls = []
    _stub_chat(monkeypatch, calls)
    made = []
    res, p = card_runner.run_card({"card": "rules_quick", "args": {"subject": "avg30"}}, ctx=lambda: made.append(1), guardrail=lambda: made.append("g"))
    assert p.engine == "law_fixed" and not made
    assert calls == [("law", "center_rule", {"subject": "avg30"}, None)]


def test_search_law_card_gets_guardrail(monkeypatch):
    calls = []
    _stub_chat(monkeypatch, calls)
    res, p = card_runner.run_card({"card": "term", "args": {"query": "표준산소농도"}}, ctx=lambda: None, guardrail=lambda: "G")
    assert p.engine == "law_search" and calls[0][3] == "G"


def test_problems_never_reach_tools(monkeypatch):
    monkeypatch.setattr(card_runner, "run_tool", lambda *a: (_ for _ in ()).throw(AssertionError("불리면 안 된다")))
    res, _ = card_runner.run_card({"card": "attention", "args": {"pollutant": "co"}}, ctx=lambda: None)
    assert res.status == "error" and "아직 볼 수 없습니다(자료 준비 중)" in res.notices[0]
    res, _ = card_runner.run_card({"card": "collection", "args": {}}, ctx=lambda: None)  # 기다리는 카드(forecast는 spec 324에서 연결)
    assert res.status == "unsupported"
