"""판정 = 룰 엔진 (T025). 규칙 v2와 슬롯별 실패 처리."""
import json

import pytest

import common
import decide

T = "2026-11-30T13:30:00"


def target(code, item="nox", status="ok", ratio=50.0, eligible=True):
    return {"stack_key": f"서울|공장|{code}", "item": item, "measured_at": T, "status": status,
            "ratio_pct": ratio, "inference_eligible": eligible, "features": {}}


def prediction(slot, model, row, **fields):
    keys = {k: row[k] for k in ("stack_key", "item", "measured_at")}
    return {slot: {"model_id": model, "predictions": [{**keys, **fields}]}}


def test_observed_bands_with_no_model_or_history():
    targets = [target(str(ratio), ratio=ratio, eligible=False) for ratio in (100, 90, 80, 70, 69)]
    rows = decide.decide_rows(decide.load_rules(), targets, {})
    assert [r["stage"] for r in rows] == ["초과", "위험", "경고", "주의", "정상"]
    assert all(r["rules_version"] == "v2" and r["entry_prob_60m"] is None for r in rows)


def test_row_count_equals_targets():
    targets = [target(str(i), ratio=float(i), eligible=i % 2 == 0) for i in range(50)]
    assert len(decide.decide_rows(decide.load_rules(), targets, {})) == 50


@pytest.mark.parametrize("ratio,status", [(104, "inspection"), (None, "missing"), (None, "ok"),
                                          (float("nan"), "ok"), (float("inf"), "ok")])
def test_invalid_observation_is_held_even_with_positive_model(ratio, status):
    row = target("1", ratio=ratio, status=status)
    pred = prediction("nox_clf", "N5.2-C", row, entry_prob_60m=0.9, entry_pred_60m=1)
    assert decide.decide_rows(decide.load_rules(), [row], pred)[0]["stage"] == "판단 보류"


@pytest.mark.parametrize("ratio,decision,expected", [(104, 1, "초과"), (95, 1, "위험"),
                                                    (50, 1, "경고"), (50, 0, "정상"), (50, None, "정상")])
def test_uses_artifact_decision_and_ignores_model_stage(ratio, decision, expected):
    row = target("1", ratio=ratio)
    pred = prediction("nox_clf", "N5.2-C", row, entry_prob_60m=0.5, entry_pred_60m=decision, pred_level_60m="초과")
    output = decide.decide_rows(decide.load_rules(), [row], pred)[0]
    assert (output["stage"], output["entry_pred_60m"]) == (expected, decision)


def test_same_stack_pollutants_independent_with_sox_partial():
    nox = target("1", ratio=60)
    sox = target("1", item="sox", ratio=60, eligible=False)
    pred = prediction("sox_clf", "S5.1-C", sox, entry_prob_60m=0.4, entry_pred_60m=1, history_cohort="partial")
    outputs = decide.decide_rows(decide.load_rules(), [nox, sox], pred)
    assert [(r["item"], r["stage"], r["entry_prob_60m"]) for r in outputs] == [
        ("nox", "정상", None), ("sox", "경고", 0.4)]


def test_primary_forecasts_are_already_in_ratio_units_and_never_raise_stage():
    nox = target("1", ratio=60)
    sox = target("1", item="sox", ratio=60)
    pred = {**prediction("nox_reg", "N6.3-R", nox, pred_ratio_60m=85.0),
            **prediction("nox_delta_reg", "N6.2-R", nox, pred_ratio_60m=115.0),
            **prediction("sox_reg", "S6.3-R", sox, pred_ratio_60m=94.0),
            **prediction("sox_delta_reg", "S6.2-R", sox, pred_ratio_60m=101.0)}
    outputs = decide.decide_rows(decide.load_rules(), [nox, sox], pred)
    assert [(r["stage"], r["pred_ratio_60m"]) for r in outputs] == [("정상", 115.0), ("정상", 94.0)]
    non_primary = {"nox_reg": pred["nox_reg"]}
    assert decide.decide_rows(decide.load_rules(), [nox], non_primary)[0]["pred_ratio_60m"] is None


@pytest.mark.parametrize("bad, msg", [
    ({"name": "x", "when": {"unknown": 1}, "stage": "정상"}, "알 수 없는 조건"),
    ({"name": "x", "when": {}, "stage": "빨강"}, "알 수 없는 단계"),
    ({"name": "x", "when": {"ratio_gte": "90"}, "stage": "정상"}, "형이 맞지"),
    ({"name": "normal", "when": {}, "stage": "정상"}, "겹친다"),
])
def test_bad_rules_fail(tmp_path, bad, msg):
    r = json.loads(decide.RULES_PATH.read_text(encoding="utf-8"))
    r["rules"].insert(0, bad)
    p = tmp_path / "rules.json"
    p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match=msg):
        decide.load_rules(p)


def test_last_rule_must_catch_all(tmp_path):
    r = json.loads(decide.RULES_PATH.read_text(encoding="utf-8"))
    r["rules"] = r["rules"][:-1]
    p = tmp_path / "rules.json"
    p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="마지막 규칙"):
        decide.load_rules(p)


@pytest.mark.parametrize("item,clf_status,reg_status,partial_status,stage,expected_prob,expected_ratio", [
    ("nox", "failed", "ok", None, "주의", None, 120.0),
    ("nox", "ok", "failed", None, "경고", 0.9, None),
    ("sox", "failed", "failed", "ok", "경고", 0.9, None),
])
def test_handler_preserves_other_slot_or_successful_sox_partial(
    fake_s3, item, clf_status, reg_status, partial_status, stage, expected_prob, expected_ratio,
):
    run_id = "20261130T1330-abcdef12"
    row = target("1", item=item, ratio=75, eligible=item == "nox")
    f_uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("features", run_id),
                            {"run_id": run_id, "as_of": T, "rows": [row]})
    reg_slot = decide.load_rules()["primary_reg"][item]
    clf_slot = f"{item}_clf"
    predictions = {**prediction(clf_slot, "N5.2-C" if item == "nox" else "S5.1-C", row,
                                entry_prob_60m=0.9, entry_pred_60m=1),
                   **prediction(reg_slot, "N6.2-R" if item == "nox" else "S6.3-R", row, pred_ratio_60m=120.0)}
    slots = {}
    for slot, status in ((clf_slot, clf_status), (reg_slot, reg_status)):
        uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("predictions", run_id, f"{slot}.json"),
                              predictions[slot])
        slots[slot] = {"status": status, "uri": uri}
    if partial_status:
        slots[clf_slot]["partial_status"] = partial_status
    out = decide.handler({"run_id": run_id, "features_uri": f_uri, "slots": slots}, s3=fake_s3)
    assert out["rules_version"] == "v2" and out["stage_counts"] == {stage: 1}
    assert out["decisions_uri"].endswith("gold/decisions/dt=2026-11-30/20261130T1330-abcdef12.json.gz")
    saved = common.get_json(fake_s3, *common.split_uri(out["decisions_uri"]))["rows"][0]
    assert (saved["entry_prob_60m"], saved["pred_ratio_60m"]) == (expected_prob, expected_ratio)


def test_rules_file_in_repo_is_valid():
    rules = decide.load_rules()
    assert rules["version"] == "v2"
    assert rules["primary_reg"] == {"nox": "nox_delta_reg", "sox": "sox_reg"}
    assert rules["rules"][-1]["when"] == {}


def test_slot_kind_uses_suffix():
    assert common.slot_kind("nox_clf") == "clf"
    assert common.slot_kind("sox_delta_reg") == "reg" and common.slot_kind("nox_reg") == "reg"
    with pytest.raises(ValueError):
        common.slot_kind("nox_delta")


def test_primary_reg_selects_delta_slot():
    """rules.json primary_reg로 주 회귀를 변화량 슬롯으로 바꾸면 판정 행 pred_ratio_60m이 그 값이 된다(#106 E 리뷰)."""
    row = target("1", ratio=60)
    p = {**prediction("nox_reg", "N6.3-R", row, pred_ratio_60m=85.0),
         **prediction("nox_delta_reg", "N6.2-R", row, pred_ratio_60m=95.0)}
    v = decide.model_values(p, {"nox": "nox_delta_reg"})[("서울|공장|1", "nox", T)]
    assert v["pred_ratio_60m"] == 95.0
    assert v["model_ids"] == {"nox_reg": "N6.3-R", "nox_delta_reg": "N6.2-R"}
    rules = {**decide.load_rules(), "primary_reg": {"nox": "nox_delta_reg"}}
    assert decide.primary_reg_slots(rules) == {"nox": "nox_delta_reg", "sox": "sox_reg"}
    rows = decide.decide_rows(rules, [target("1", ratio=60)], p)
    assert rows[0]["pred_ratio_60m"] == 95.0


def test_rules_file_primary_reg_defaults_to_direct():
    assert decide.primary_reg_slots({}) == {"nox": "nox_reg", "sox": "sox_reg"}


@pytest.mark.parametrize("bad", [{"nox": "sox_reg"}, {"nox": "nox_clf"}, {"nox": "nox_lstm"}])
def test_primary_reg_must_be_same_item_regression(tmp_path, bad):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({**decide.load_rules(), "primary_reg": bad}), encoding="utf-8")
    with pytest.raises(ValueError):
        decide.load_rules(path)
