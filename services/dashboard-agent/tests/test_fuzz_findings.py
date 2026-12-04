"""카드 경로 넓게 두드리기(2026-12-04, 모델 없이 카드를 직접 집음)에서 나온 것들. 서버가 멈추던 곳과 막다른 길."""

from __future__ import annotations

from app.tools import catalog as C
from app.tools.card_runner import follow_up, run_card
from app.tools.catalog import josa
from app.tools.plan_call import Ctx, run_tool
from tests.conftest import NOW
from tests.test_invariants import world  # noqa: F401

V = C.load().version


def card(pgdb, c, args):
    return run_card({"card": c, "args": args, "version": V}, ctx=lambda: Ctx(pgdb, NOW, []))


def test_josa_follows_the_last_syllable():
    assert (josa("날짜", "을를"), josa("용어", "을를"), josa("별표·조", "을를"), josa("물질", "은는")) == ("를", "를", "를", "은")
    assert josa("먼지(TSP)", "은는") == "는" and josa("NOx", "을를") == "을(를)"


def test_messages_use_the_right_particle_and_short_echo(pgdb):
    r, p = card(pgdb, "rank", {"scope": "national", "period": "date"})
    assert "날짜를 입력해" in " ".join(r.notices)
    r = run_tool("attention", {"scope": "site_named", "name": "가" * 300}, Ctx(pgdb, NOW, []))
    assert r.status == "error" and len(r.notices[0]) < 80


def test_site_card_with_a_stack_id_uses_its_site_instead_of_crashing(pgdb):
    for c in ("site", "region_compare", "complaint"):
        r, _ = card(pgdb, c, {"scope": "site_selected", "target": "S1:1"})
        assert r.status in ("ok", "empty"), (c, r.status, r.notices)


def test_report_for_a_region_without_values_renders(world):  # noqa: F811
    client, _ = world
    b = client.post("/agent/card", json={"plan": {"card": "report", "args": {"scope": "region", "region": "울산"}, "version": V}})
    assert b.status_code == 200 and b.json()["result"]["status"] in ("ok", "empty")


def test_malformed_plan_args_is_not_a_500(world):  # noqa: F811
    client, _ = world
    b = client.post("/agent/card", json={"plan": {"card": "value", "args": "x"}})
    assert b.status_code == 200 and b.json()["result"]["status"] == "error"


def test_empty_trend_offers_the_gaps_card(pgdb):
    r, p = card(pgdb, "trend", {"scope": "stack_selected", "target": "S4:1", "period": "h24"})
    assert r.status == "empty"
    nxt = follow_up(r, p, frozenset(), pgdb)
    assert nxt and nxt["plan"]["card"] == "gaps" and "빈 구간" in nxt["title"]


def test_compare_title_names_the_stack(pgdb):
    r, _ = card(pgdb, "compare", {"scope": "stack_selected", "target": "S1:1"})
    assert "가나에너지" in r.title


def test_a_wrong_stack_number_offers_that_sites_stacks(pgdb):
    r = run_tool("value", {"scope": "stack_selected", "target": "S1:99"}, Ctx(pgdb, NOW, []))
    assert r.status == "needs_input" and "99번 굴뚝이 없습니다" in r.needs["message"] and r.needs["options"]
