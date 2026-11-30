import json

import pytest

import invoke


def test_no_active_slots_skips(monkeypatch):
    monkeypatch.setenv("SLOTS", "{}")
    out = invoke.handler({"run_id": "20261130T1430-x", "features_uri": "s3://b/never-read"})
    assert out == {"slots": {}, "result": "skipped_no_model"}


def test_slot_config_is_checked():
    ok = {"nox_clf": {"item": "nox", "endpoint": "tms-inference-nox-clf"}}
    assert invoke.active_slots(json.dumps(ok)) == ok
    with pytest.raises(ValueError, match="알 수 없는 슬롯"):
        invoke.active_slots(json.dumps({"co_clf": {"item": "co", "endpoint": "x"}}))
    with pytest.raises(ValueError, match="맞지 않다"):
        invoke.active_slots(json.dumps({"nox_clf": {"item": "sox", "endpoint": "x"}}))
