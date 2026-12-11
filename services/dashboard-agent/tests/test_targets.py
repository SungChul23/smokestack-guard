"""app/targets.py: 대화에서 '무엇을 가리키나'를 정하는 한 곳(2026-12-04)."""

from __future__ import annotations

from app import targets
from app.tools.core import PsycopgDb, stack_refs


def test_labels_and_named_args(pgdb):
    db = PsycopgDb(pgdb.conn)
    assert targets.label_of(db, "S1:2") == "가나에너지(주) 굴뚝 2" and targets.label_of(db, "S2") == "다라화학㈜(사업장)"
    assert targets.label_of(db, "NOPE:1") is None and targets.name_of(db, "S2") == "다라화학㈜"
    assert targets.named_args(db, {"scope": "stack_selected", "target": "S1:2", "period": "h24"}) == {"scope": "stack_named", "period": "h24", "name": "가나에너지(주) 굴뚝 2"}
    assert targets.named_args(db, {"scope": "site_selected", "target": "S2"})["name"] == "다라화학㈜"


def test_known_pins_only_names_the_model_was_shown(pgdb):
    db = PsycopgDb(pgdb.conn)
    known = targets.Known.build(db, [{"args": {"target": "S1:2"}, "shown_targets": {"마바제철주식회사굴뚝1": "S3:1"}}], prev_target=("S2", "다라화학㈜(사업장)"))
    args = {"scope": "stack_named", "name": "가나에너지(주) 굴뚝 2", "period": "latest"}
    assert targets.pin(args, known) == "S1:2" and args == {"scope": "stack_selected", "target": "S1:2", "period": "latest"}
    args = {"scope": "stack_named", "name": "마바제철 주식회사 굴뚝 1"}
    assert targets.pin(args, known) == "S3:1"  # 띄어쓰기 무시
    site = {"scope": "site_named", "name": "다라화학㈜(사업장)"}
    assert targets.pin(site, known) == "S2" and site["scope"] == "site_selected"
    other = {"scope": "stack_named", "name": "가나에너지 1번"}
    assert targets.pin(other, known) is None and other["name"] == "가나에너지 1번"  # 보인 적 없는 이름은 이름 해석으로


def test_row_target_and_turn_target(pgdb):
    db = PsycopgDb(pgdb.conn)
    refs = stack_refs(db, ["S1지역|S1사업장|1"])
    assert targets.row_target(refs, {"stack_key": "S1지역|S1사업장|1", "subject": "굴뚝 1"}) == ("가나에너지(주) 굴뚝 1", "S1:1")
    assert targets.row_target(refs, {"site_id": "S2", "display_name": "다라화학㈜"}) == ("다라화학㈜", "S2")
    assert targets.row_target(refs, {"slot": "11:00", "value": 3}) == ("", None)
    ev = {"plan": {"card": "value", "args": {"scope": "stack_named", "name": "다라화학 1번"}}, "result": {"status": "ok"}}
    assert targets.turn_target(db, ev, "stack") == {"id": "S2:1", "label": "다라화학㈜ 굴뚝 1"}
    assert targets.turn_target(db, {**ev, "result": {"status": "error"}}, "stack") is None
