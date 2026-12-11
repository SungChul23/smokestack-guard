"""같은 사업장에 같은 굴뚝 번호가 둘 이상(운영 4곳, 2026-12-04 확인). 화면(대시보드 API)과 같은 규칙으로 '1', '1-2'로 구분한다.
늘어나도 규칙으로 처리된다: (번호, stack_key) 순서로 둘째부터 -2, -3."""

from __future__ import annotations

import pytest

from app.tools.core import site_screen_codes, stack_key_of, stack_label, target_of
from app.tools.plan_call import Ctx, resolve_scope, split_name_code
from tests.conftest import NOW, stack_key

DUP = "S3지역|S3사업장|1b"  # 마바제철의 두 번째 '1번' 굴뚝


@pytest.fixture
def dup(pgdb):
    pgdb.conn.execute("INSERT INTO ref.stack (stack_key, area_nm, fact_manage_nm, stack_code, source) VALUES (%s,'S3지역','S3사업장','1','site_list')", (DUP,))
    try:
        yield pgdb
    finally:
        pgdb.conn.execute("DELETE FROM ref.stack WHERE stack_key = %s", (DUP,))


def test_screen_codes_follow_the_dashboard_rule(dup):
    assert site_screen_codes(dup, "S3") == [("1", stack_key("S3", "1")), ("1-2", DUP)]
    assert stack_key_of(dup, "S3", "1-2") == DUP and stack_key_of(dup, "S3", "1") == stack_key("S3", "1")
    assert target_of(dup, DUP) == "S3:1-2" and target_of(dup, stack_key("S3", "1")) == "S3:1"
    assert stack_label(dup, DUP) == "마바제철 주식회사 굴뚝 1-2"


def test_names_and_screen_ids_reach_the_second_stack(dup):
    ctx = Ctx(dup, NOW, [])
    assert split_name_code("마바제철 굴뚝 1-2") == ("마바제철", "1-2")
    by_name = resolve_scope(ctx, {"scope": "stack_named", "name": "마바제철 1-2번 굴뚝"}, "value", want="stack")
    by_id = resolve_scope(ctx, {"scope": "stack_selected", "target": "S3:1-2"}, "value", want="stack")
    assert by_name.stack_key == by_id.stack_key == DUP


def test_asking_without_a_number_offers_both(dup):
    r = resolve_scope(Ctx(dup, NOW, []), {"scope": "stack_named", "name": "마바제철"}, "value", want="stack")
    assert r.status == "needs_input" and [o["id"] for o in r.needs["options"]] == ["S3:1", "S3:1-2"]


def test_a_bare_number_shared_by_two_stacks_asks_instead_of_guessing(dup):
    """'마바제철 1번'은 굴뚝 1과 1-2 둘 다다: 짐작하지 않고 고르게 한다(사용자 흉내 시험에서 발견, 2026-12-04). '1-2번'은 그대로."""
    ctx = Ctx(dup, NOW, [])
    r = resolve_scope(ctx, {"scope": "stack_named", "name": "마바제철 1번 굴뚝"}, "value", want="stack")
    assert r.status == "needs_input" and [o["id"] for o in r.needs["options"]] == ["S3:1", "S3:1-2"] and "1번 굴뚝이 2개" in r.needs["message"]
    assert resolve_scope(ctx, {"scope": "stack_named", "name": "마바제철 1-2번 굴뚝"}, "value", want="stack").stack_key == DUP


def test_names_of_a_long_table_take_two_queries(dup):
    """표 뒤의 후속 질문이 굴뚝마다 8번씩 물어 15초 늦었다(12-10). 몇 곳이든 조회 두 번이고 이름·id는 한 곳씩 볼 때와 같다."""
    from app.targets import canonical_shown

    class Count:
        n = 0

        def query(self, *a):
            Count.n += 1
            return dup.query(*a)

    keys = [r["stack_key"] for r in dup.query("SELECT stack_key FROM ref.v_stack WHERE site_id IS NOT NULL")]
    shown = [{"rank": i, "id": k, "label": "굴뚝"} for i, k in enumerate(keys, 1)]
    ev, known = canonical_shown(Count(), {"shown": shown, "parts": [{"shown": shown}, {"shown": [{"id": "없는|굴뚝|1", "label": "그대로"}]}]})
    assert len(keys) > 3 and Count.n == 2
    assert [s["label"] for s in ev["shown"]] == [stack_label(dup, k) for k in keys] == [s["label"] for s in ev["parts"][0]["shown"]]
    assert set(known.values()) == {target_of(dup, k) for k in keys} and ev["parts"][1]["shown"][0]["label"] == "그대로"
