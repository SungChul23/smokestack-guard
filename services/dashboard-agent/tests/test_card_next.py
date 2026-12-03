"""꼬리물기(카드노출_추천방향 4장): 카드 결과 → 다음 카드 1장. 서버가 고르고(모델 호출 없음) 만든 계획은 검사를 통과한 것만 보낸다."""

from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from app.db import get_conn
from app.main import app
from app.tools import catalog as C
from app.tools.card_runner import follow_up, run_card
from app.tools.core import ToolResult
from app.tools.plan_call import Ctx
from tests.conftest import NOW

CAT = C.load()
RULES = [(card, i, r) for card, rules in CAT.next_rules.items() for i, r in enumerate(rules)]


def _value_for(op: str):
    """조건을 만족하는 값 하나."""
    if op == "null":
        return None
    if op == "notnull":
        return 1
    kind, _, want = op.partition(":")
    if kind == "gte":
        return float(want)
    if kind == "gt":
        return float(want) + 1
    if kind == "lte":
        return float(want)
    if kind == "lt":
        return float(want) - 1
    if kind == "eq":
        return want
    if kind == "in":
        return want.split("|")[0]
    raise AssertionError(op)


def _scene(card_id: str, rule: dict):
    """규칙의 조건을 만족하는 계획·행·요약을 만든다."""
    cond = rule.get("if", {})
    args: dict = {}
    for k, op in cond.items():
        if k.startswith("arg."):
            args[k[4:]] = _value_for(op)
    scope = args.get("scope") or C.with_defaults(CAT.cards[card_id], args).get("scope")
    if scope in ("stack_selected", "site_selected"):
        args.setdefault("scope", scope)
        args["target"] = "S1:1" if scope == "stack_selected" else "S1"
    prep = C.prepare({"card": card_id, "args": args})
    assert prep.status == "ok", (card_id, prep.notices)
    row = {"stack_key": "k1", "subject": "가나에너지(주) 굴뚝 1", **rule.get("rowWhere", {})}
    if rule.get("rowMax"):
        row[rule["rowMax"]] = 50.0
    for field in rule.get("rowArgs", {}).values():
        row[field] = "경기도"
    summary: dict = {}
    n_rows = 1
    for k, op in cond.items():
        if k == "rows":
            n_rows = int(_value_for(op))
        elif k.startswith("rows.0."):
            row[k.split(".", 2)[2]] = _value_for(op)
        elif k.startswith("summary."):
            cur = summary
            parts = k.split(".")[1:]
            for p in parts[:-1]:
                cur = cur.setdefault(p, {})
            cur[parts[-1]] = _value_for(op)
    return prep, [dict(row) for _ in range(n_rows)], summary


@pytest.mark.parametrize(("card_id", "i", "rule"), RULES, ids=[f"{c}-{i}" for c, i, _ in RULES])
def test_every_next_rule_builds_a_plan_that_passes_the_catalog_check(card_id, i, rule):
    only = dataclasses.replace(CAT, next_rules={card_id: [rule]})
    prep, rows, summary = _scene(card_id, rule)
    nxt = C.pick_next(prep, rows, summary, row_target=lambda _r: "S2:1", same_subject=lambda _a: "다라화학㈜ 굴뚝 1", cat=only)
    assert nxt is not None, (card_id, i)
    assert nxt["plan"]["card"] == rule["card"] and nxt["plan"]["version"] == CAT.version
    assert C.prepare(nxt["plan"]).status == "ok"
    assert "{subject}" not in nxt["title"] and nxt["reason"]
    if rule.get("target") in ("row0", "rowWhere", "rowMax"):
        assert nxt["plan"]["args"]["target"] == "S2:1" and nxt["plan"]["args"]["scope"] == "stack_selected"


def test_cards_and_rule_targets_exist():
    for card_id, rules in CAT.next_rules.items():
        assert card_id in CAT.cards, card_id
        for r in rules:
            assert r["card"] in CAT.cards and CAT.cards[r["card"]]["readiness"] == "ready", r


def test_first_matching_rule_wins_and_seen_plans_are_skipped():
    prep = C.prepare({"card": "attention", "args": {"condition": "exceed", "period": "latest"}})
    rows = [{"stack_key": "k", "subject": "가 굴뚝 1"}]
    nxt = C.pick_next(prep, rows, {}, row_target=lambda _r: "S1:1")
    assert nxt and nxt["plan"]["card"] == "trend" and nxt["title"] == "가 굴뚝 1 24시간 추이"
    # 이미 본 계획이면 다음 규칙으로(넘은 곳이 있으니 '가까운 곳' 규칙은 맞지 않아) 없음
    assert C.pick_next(prep, rows, {}, {nxt["key"]}, row_target=lambda _r: "S1:1") is None
    # 행에서 대상을 못 찾으면 그 규칙은 건너뛴다
    assert C.pick_next(prep, rows, {}, row_target=lambda _r: None) is None


def test_zero_exceed_offers_the_near_view_of_the_same_range():
    prep = C.prepare({"card": "attention", "args": {"scope": "region", "region": "경기", "condition": "exceed", "period": "latest"}})
    nxt = C.pick_next(prep, [], {})
    assert nxt and nxt["plan"]["card"] == "attention"
    assert {"scope": "region", "region": "경기", "condition": "near", "threshold": 90, "period": "latest"}.items() <= nxt["plan"]["args"].items()
    assert nxt["reason"].startswith("넘은 곳은 없습니다")


def test_plan_key_ignores_order_and_empty_values_but_not_defaults():
    a = C.prepare({"card": "rank", "args": {"period": "yesterday", "scope": "national"}})
    b = C.prepare({"card": "rank", "args": {"scope": "national", "name": "", "period": "yesterday"}})
    c = C.prepare({"card": "rank", "args": {}})  # 기본값을 채우면 같은 계획
    assert a.key == b.key == c.key
    assert C.prepare({"card": "rank", "args": {"period": "today"}}).key != a.key


@pytest.mark.parametrize("status", ["error", "needs_input", "unsupported"])
def test_no_next_after_errors_choices_or_waiting_cards(status):
    prep = C.prepare({"card": "rank", "args": {}})
    assert follow_up(ToolResult("rank", status, rows=[{"stack_key": "k", "subject": "s"}]), prep, frozenset(), None) is None


def test_real_rows_resolve_to_the_stack_target(pgdb):
    ctx = Ctx(pgdb, NOW, ["S1"])
    result, prep = run_card({"card": "attention", "args": {"scope": "national", "condition": "exceed", "period": "yesterday"}}, ctx=lambda: ctx)
    nxt = follow_up(result, prep, frozenset(), ctx.db)
    assert nxt and nxt["plan"]["card"] == "trend" and nxt["plan"]["args"]["target"] == "S1:1"
    r2, p2 = run_card(nxt["plan"], ctx=lambda: ctx)  # 꼬리물기 계획은 그대로 실행된다
    assert r2.status == "ok" and p2.key == nxt["key"]
    nxt2 = follow_up(r2, p2, frozenset({prep.key, p2.key}), ctx.db)  # 추이 → 이번 달 초과 이력(같은 굴뚝)
    assert nxt2 and nxt2["plan"]["card"] == "exceed" and nxt2["plan"]["args"]["target"] == "S1:1" and nxt2["title"].startswith("가나에너지(주) 굴뚝 1")



def test_missing_list_puts_never_received_first_and_offers_why_it_is_empty(pgdb):
    """미수신 목록은 받은 칸이 적은 순(아예 안 들어온 곳 먼저), 꼬리물기는 첫 굴뚝의 '빈 구간과 원인'(목록에 이미 있는 '마지막 정상 수신'을 다시 권하지 않는다, 2026-12-03)."""
    ctx = Ctx(pgdb, NOW, [])
    result, prep = run_card({"card": "reception", "args": {"scope": "national", "view": "missing", "period": "yesterday"}}, ctx=lambda: ctx)
    assert [r["n_rows"] for r in result.rows] == sorted(r["n_rows"] for r in result.rows)
    assert result.rows[0]["subject"].startswith("사아정유")  # 관측이 하나도 없는 굴뚝이 맨 위(이름순이면 다라화학이 먼저였다)
    nxt = follow_up(result, prep, frozenset(), ctx.db)
    assert nxt["plan"]["card"] == "gaps" and nxt["plan"]["args"]["target"] == "S4:1" and nxt["plan"]["args"]["period"] == "yesterday"
    assert nxt["title"] == "사아정유 굴뚝 1 어제 빈 구간과 원인" and "왜 비었는지" in nxt["reason"]


def test_missing_list_for_now_falls_back_to_todays_gaps():
    prep = C.prepare({"card": "reception", "args": {"scope": "national", "view": "missing", "period": "latest"}})
    nxt = C.pick_next(prep, [{"stack_key": "k", "subject": "가 굴뚝 1"}], {}, row_target=lambda _r: "S1:1")
    assert nxt["plan"]["card"] == "gaps" and nxt["plan"]["args"]["period"] == "today"  # 빈 구간 카드에는 '지금'이 없어 오늘로


# ── 2026-12-03 점검: 질문 맥락(기간·방향·결과)에 맞는 꼬리물기 ─────────────
@pytest.mark.parametrize(
    ("plan", "want_card", "want_args", "want_title"),
    [
        # 기간을 물려준다: '어제 초과한 곳' → 그 굴뚝 어제 추이(24시간이 아니라)
        ({"card": "attention", "args": {"scope": "national", "condition": "exceed", "period": "yesterday"}}, "trend", {"target": "S1:1", "period": "yesterday"}, "가나에너지(주) 굴뚝 1 어제 추이"),
        # '지금'은 추이 카드에 없어 24시간으로
        ({"card": "attention", "args": {"scope": "national", "condition": "near", "period": "latest"}}, "trend", {"target": "S1:2", "period": "h24"}, "가나에너지(주) 굴뚝 2 24시간 추이"),
        # 값 하나(어제 최댓값) → 같은 기간 추이
        ({"card": "value", "args": {"scope": "stack_selected", "target": "S1:1", "period": "yesterday", "measure": "max"}}, "trend", {"period": "yesterday"}, "가나에너지(주) 굴뚝 1 어제 추이"),
        # 추이에서 넘은 적이 있으면 초과 이력, 기준 가까이면 기준까지 여유
        ({"card": "trend", "args": {"scope": "stack_selected", "target": "S1:1", "period": "yesterday"}}, "exceed", {"show": "count"}, "가나에너지(주) 굴뚝 1 이번 달 초과 이력"),
        ({"card": "trend", "args": {"scope": "stack_selected", "target": "S1:2", "period": "h24"}}, "value", {"measure": "margin"}, "가나에너지(주) 굴뚝 2 지금 기준까지 여유"),
        # 정상 값이 한 번도 없는 굴뚝의 마지막 정상 수신 → 3일 빈 구간
        ({"card": "last_ok", "args": {"scope": "stack_selected", "target": "S4:1"}}, "gaps", {"period": "h72"}, "사아정유 굴뚝 1 3일 빈 구간과 원인"),
        # 사업장 굴뚝 전체 → 기준 대비가 가장 높은 굴뚝(목록은 굴뚝 번호순이라 첫 행이 아니다)
        ({"card": "site", "args": {"scope": "site_selected", "target": "S1", "show": "stacks", "period": "yesterday", "measure": "mean"}}, "stack_summary", {"target": "S1:1"}, "가나에너지(주) 굴뚝 1 한 장 요약"),
    ],
)
def test_next_follows_the_question_context(pgdb, plan, want_card, want_args, want_title):
    ctx = Ctx(pgdb, NOW, [])
    result, prep = run_card(plan, ctx=lambda: ctx)
    nxt = follow_up(result, prep, frozenset(), ctx.db)
    assert nxt, (plan, result.status, result.summary)
    assert nxt["plan"]["card"] == want_card and want_args.items() <= nxt["plan"]["args"].items(), nxt["plan"]
    assert nxt["title"] == want_title


def test_trend_with_no_exceed_and_far_from_limit_offers_nothing(pgdb):
    ctx = Ctx(pgdb, NOW, [])
    result, prep = run_card({"card": "trend", "args": {"scope": "stack_selected", "target": "S1:1", "period": "today"}}, ctx=lambda: ctx)
    assert result.summary["max_ratio_pct"] < 90 and follow_up(result, prep, frozenset(), ctx.db) is None  # 오늘 내내 기준의 40%: 초과 이력을 권하지 않는다


def test_low_rank_is_not_called_first_place():
    prep = C.prepare({"card": "rank", "args": {"direction": "low"}})
    nxt = C.pick_next(prep, [{"stack_key": "k", "subject": "가 굴뚝 1"}], {}, row_target=lambda _r: "S1:1")
    assert nxt["reason"] == "가장 낮은 굴뚝 자세히"


# ── 보는 사람 기준(2026-12-03): 전국은 지역으로 좁히고, 지역·사업장·즐겨찾기는 굴뚝으로 바로 ─────
ROWS5 = [{"stack_key": f"k{i}", "subject": f"가 굴뚝 {i}", "sido": "경기도" if i == 1 else "충청북도"} for i in range(1, 6)]


def test_national_viewer_with_many_rows_narrows_to_the_worst_region_first():
    prep = C.prepare({"card": "attention", "args": {"scope": "national", "condition": "exceed", "period": "yesterday"}})
    nxt = C.pick_next(prep, ROWS5, {}, row_target=lambda _r: "S1:1")
    assert nxt["plan"]["card"] == "attention" and {"scope": "region", "region": "경기도", "condition": "exceed", "period": "yesterday"}.items() <= nxt["plan"]["args"].items()
    assert nxt["title"] == "경기도만 보기" and "target" not in nxt["plan"]["args"]
    # 지역을 이미 봤으면 굴뚝으로
    again = C.pick_next(prep, ROWS5, {}, {nxt["key"]}, row_target=lambda _r: "S1:1")
    assert again["plan"]["card"] == "trend" and again["plan"]["args"]["target"] == "S1:1"


@pytest.mark.parametrize("scope_args", [{"scope": "region", "region": "경기"}, {"scope": "favorites"}])
def test_region_and_favorites_viewers_go_straight_to_the_stack(scope_args):
    prep = C.prepare({"card": "attention", "args": {**scope_args, "condition": "exceed", "period": "yesterday"}})
    nxt = C.pick_next(prep, ROWS5, {}, row_target=lambda _r: "S1:1")
    assert nxt["plan"]["card"] == "trend" and nxt["plan"]["args"]["target"] == "S1:1"


def test_few_rows_nationally_go_straight_to_the_stack():
    prep = C.prepare({"card": "attention", "args": {"scope": "national", "condition": "exceed", "period": "yesterday"}})
    assert C.pick_next(prep, ROWS5[:2], {}, row_target=lambda _r: "S1:1")["plan"]["card"] == "trend"


def test_missing_list_nationally_also_narrows_to_a_region():
    prep = C.prepare({"card": "reception", "args": {"scope": "national", "view": "missing", "period": "today"}})
    nxt = C.pick_next(prep, ROWS5, {}, row_target=lambda _r: "S1:1")
    assert nxt["plan"]["card"] == "reception" and nxt["plan"]["args"]["region"] == "경기도" and nxt["plan"]["args"]["view"] == "missing"


def test_region_plan_from_a_row_runs_on_real_data(pgdb):
    """행의 시도 이름(경기도)으로 만든 지역 범위가 실제로 조회된다."""
    ctx = Ctx(pgdb, NOW, [])
    result, _ = run_card({"card": "attention", "args": {"scope": "region", "region": "경기도", "condition": "exceed", "period": "yesterday"}}, ctx=lambda: ctx)
    assert result.status == "ok" and result.rows[0]["sido"] == "경기도"


@pytest.mark.parametrize(("scope_args", "n_events", "want"), [
    ({"scope": "stack_selected", "target": "S1:1"}, 1, "rules_quick"),  # 사업장 담당자: 한 번이라도 넘었으면 보고 규정
    ({"scope": "national"}, 1, None),                                    # 전국은 한 번으로는 권하지 않음
    ({"scope": "national"}, 2, "rules_quick"),                           # 반복이면 전국도
])
def test_report_rule_after_exceed_history_depends_on_the_viewer(scope_args, n_events, want):
    prep = C.prepare({"card": "exceed", "args": {**scope_args, "show": "count", "period": "month"}})
    nxt = C.pick_next(prep, [{"stack_key": "k", "subject": "가 굴뚝 1", "n_events": n_events}], {}, row_target=lambda _r: "S1:1")
    assert (nxt["plan"]["card"] if nxt else None) == want

@pytest.fixture
def client(pgdb, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.setenv("AGENT_FIXED_NOW", NOW.isoformat(timespec="minutes"))
    app.dependency_overrides[get_conn] = lambda: pgdb.conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_card_route_returns_plan_key_and_next_and_respects_seen(client, caplog):
    plan = {"card": "attention", "args": {"scope": "national", "condition": "exceed", "period": "yesterday"}}
    with caplog.at_level("INFO", logger="agent"):
        body = client.post("/agent/card", json={"plan": plan, "source": "starter"}).json()
    assert body["plan_key"] == C.prepare(plan).key
    assert body["next"]["plan"]["card"] == "trend" and body["next"]["plan"]["args"]["target"] == "S1:1"
    assert any('"event": "agent_card"' in r.message and '"source": "starter"' in r.message and '"next_card": "trend"' in r.message for r in caplog.records)
    again = client.post("/agent/card", json={"plan": plan, "seen": [body["next"]["key"]]}).json()
    assert again["next"] is None  # 이미 본 추이는 다시 권하지 않는다


def test_card_route_gives_no_next_for_errors(client):
    body = client.post("/agent/card", json={"plan": {"card": "rank", "args": {"bogus": 1}}}).json()
    assert body["result"]["status"] == "error" and body["next"] is None and body["plan_key"] is None
