"""준비된 DB 카드의 모든 갈래 조합을 실제 시험 DB의 SQL까지 끝까지 실행한다.

tests/test_catalog.py는 카탈로그 검사(prepare)까지만 본다. 여기서는 규칙이 허용한 조합마다
카탈로그 검사 → 엔진 → 도구 → SQL을 실제로 돌려, 리팩토링이나 카드 정의 변경이 SQL 쪽을 깨지 않는지 본다.
규칙이 막은 조합(예: '최신 값' + '오늘')은 화면도 보내지 않으므로 건너뛴다.
"""

from __future__ import annotations

import json

import pytest

from app.tools import catalog as C
from app.tools.card_runner import run_card
from app.tools.plan_call import Ctx
from tests.conftest import NOW
from tests.test_catalog import CAT, combos, filled

# 시험 DB(conftest)에 실제로 있는 값: 하나로 정해지는 이름, 지역, 시험 '지금'(2026-11-12) 이전 날짜
REAL = {"name": "가나에너지 1번", "name_b": "다라화학 1번", "region": "경기",
        "date": "2026-11-10", "date_a": "2026-11-10", "date_b": "2026-11-10", "date_from": "2026-11-10", "date_to": "2026-11-11"}


def _cases():
    out = []
    for card in CAT.cards.values():
        if card["readiness"] != "ready" or card.get("engine", "db") != "db":
            continue
        for i, combo in enumerate(combos(card)):
            args = filled(card, combo)
            for k, v in REAL.items():
                if k in args or (k == "region" and args.get("scope") == "region"):
                    args[k] = v
            plan = {"card": card["id"], "args": args}
            if C.prepare(plan).status != "ok":
                continue
            out.append(pytest.param(plan, id=f"{card['id']}-{i}-{json.dumps(combo, ensure_ascii=False)}"))
    return out


CASES = _cases()


def test_the_sweep_covers_every_ready_db_card():
    cards = {c["id"] for c in CAT.cards.values() if c["readiness"] == "ready" and c.get("engine", "db") == "db"}
    assert {p.values[0]["card"] for p in CASES} == cards
    assert len(CASES) > 500


@pytest.mark.parametrize("plan", CASES)
def test_every_branch_runs_on_real_sql(plan, pgdb):
    r, prep = run_card(plan, ctx=lambda: Ctx(pgdb, NOW, ["S1"]))
    assert prep.status == "ok"
    assert r.status in ("ok", "empty", "needs_input"), (plan, prep.tool, prep.args, r.status, r.notices)
