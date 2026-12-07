"""판정 = 룰 엔진 (T025). 규칙 파일 v0 + 시험용 모델 규칙."""
import copy
import json

import pytest

import common
import decide

T = "2026-11-30T13:30:00"


def target(code, item="nox", status="ok", ratio=50.0, eligible=True):
    return {"stack_key": f"서울|공장|{code}", "item": item, "measured_at": T, "status": status,
            "ratio_pct": ratio, "inference_eligible": eligible, "features": {}}


def rules_with_model(tmp_path, prob=0.318):
    r = json.loads(decide.RULES_PATH.read_text(encoding="utf-8"))
    r["version"] = "test-model"
    # 현재 값 초과 다음, 현재 값 위험 앞에 모델 규칙
    r["rules"].insert(3, {"name": "model_entry", "when": {"prob_gte": prob}, "stage": "위험"})
    r["rules"].insert(4, {"name": "model_ratio_warn", "when": {"pred_gte": 80, "pred_lt": 90}, "stage": "경고"})
    p = tmp_path / "rules.json"
    p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    return decide.load_rules(p)


def preds(slot, model_id, **by_code):
    field = "entry_prob_60m" if slot.endswith("clf") else "pred_ratio_60m"
    return {slot: {"model_id": model_id, "predictions": [
        {"stack_key": f"서울|공장|{c}", "item": "nox", "measured_at": T, field: v, "pred_level_60m": "초과"}
        for c, v in by_code.items()]}}


def test_v0_rules_without_model():
    rules = decide.load_rules()
    rows = decide.decide_rows(rules, [
        target("1", ratio=104), target("2", ratio=95), target("3", ratio=85), target("4", ratio=72),
        target("5", ratio=40), target("6", eligible=False), target("7", status="inspection", ratio=None),
        target("8", status="missing", ratio=None, eligible=False),
    ], {})
    got = [(r["stage"], r["rule"]) for r in rows]
    assert got == [("초과", "current_exceed"), ("위험", "current_danger"), ("경고", "current_warn"),
                   ("주의", "current_caution"), ("정상", "normal"), ("판단 보류", "insufficient_history"),
                   ("판단 보류", "status_not_ok"), ("판단 보류", "status_not_ok")]
    assert all(r["rules_version"] == "v1" and r["model_ids"] == {} for r in rows)


def test_row_count_equals_targets():
    targets = [target(str(i), ratio=float(i)) for i in range(50)]
    assert len(decide.decide_rows(decide.load_rules(), targets, {})) == 50


def test_first_matching_rule_wins_and_current_exceed_beats_model(tmp_path):
    rules = rules_with_model(tmp_path)
    p = preds("nox_clf", "N3-C", **{"1": 0.05, "2": 0.5, "3": 0.1})
    rows = decide.decide_rows(rules, [target("1", ratio=104), target("2", ratio=60), target("3", ratio=60)], p)
    assert [(r["stage"], r["rule"]) for r in rows] == [
        ("초과", "current_exceed"), ("위험", "model_entry"), ("정상", "normal")]
    assert rows[1]["entry_prob_60m"] == 0.5 and rows[1]["model_ids"] == {"nox_clf": "N3-C"}
    assert rows[1]["rules_version"] == "test-model"


def test_regression_band_and_missing_value_never_matches(tmp_path):
    rules = rules_with_model(tmp_path)
    p = preds("nox_reg", "N1-R", **{"1": 85.0})
    rows = decide.decide_rows(rules, [target("1", ratio=60), target("2", ratio=60)], p)
    assert rows[0]["rule"] == "model_ratio_warn" and rows[0]["pred_ratio_60m"] == 85.0
    assert rows[1]["rule"] == "normal" and rows[1]["pred_ratio_60m"] is None  # 결과 없으면 비교 조건은 안 맞음


def test_response_stage_field_is_ignored(tmp_path):
    rules = rules_with_model(tmp_path)
    rows = decide.decide_rows(rules, [target("1", ratio=50)], preds("nox_clf", "N3-C", **{"1": 0.01}))
    assert rows[0]["stage"] == "정상"  # 응답의 pred_level_60m "초과"는 쓰지 않는다 (FR-018)


def test_changing_threshold_only_changes_matching_rows(tmp_path):
    p = preds("nox_clf", "N3-C", **{"1": 0.35, "2": 0.9})
    targets = [target("1", ratio=60), target("2", ratio=60)]
    low = decide.decide_rows(rules_with_model(tmp_path, prob=0.3), targets, p)
    high = decide.decide_rows(rules_with_model(tmp_path, prob=0.4), targets, p)
    assert [r["stage"] for r in low] == ["위험", "위험"]
    assert [r["stage"] for r in high] == ["정상", "위험"]  # SC-008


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


def test_handler_writes_decisions_and_skips_failed_slots(fake_s3):
    run_id = "20261130T1330-abcdef12"
    f_uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("features", run_id),
                            {"run_id": run_id, "as_of": T, "rows": [target("1", ratio=60)]})
    p_uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("predictions", run_id, "nox_clf.json"),
                            preds("nox_clf", "N3-C", **{"1": 0.9})["nox_clf"])
    slots = {"nox_clf": {"status": "failed", "uri": p_uri}}
    out = decide.handler({"run_id": run_id, "features_uri": f_uri, "slots": slots}, s3=fake_s3)
    assert out["rules_version"] == "v1" and out["stage_counts"] == {"정상": 1}
    body = common.get_json(fake_s3, *common.split_uri(out["decisions_uri"]))
    assert out["decisions_uri"].endswith("gold/decisions/dt=2026-11-30/20261130T1330-abcdef12.json.gz")
    assert body["rows"][0]["entry_prob_60m"] is None  # 실패한 슬롯 결과는 쓰지 않음


def test_rules_file_in_repo_is_valid():
    rules = decide.load_rules()
    assert rules["version"] == "v1"
    assert {r["stage"] for r in rules["rules"]} <= set(common.ALL_STAGES)
    assert copy.deepcopy(rules)["rules"][-1]["when"] == {}


def test_partial_history_row_with_model_result_is_not_held():
    rules = decide.load_rules()
    partial = target("9", item="sox", ratio=60, eligible=False)
    no_model = target("8", item="sox", ratio=60, eligible=False)
    p = {"sox_clf": {"model_id": "S3-C", "predictions": [
        {"stack_key": "서울|공장|9", "item": "sox", "measured_at": T, "entry_prob_60m": 0.7}]}}
    rows = decide.decide_rows(rules, [partial, no_model], p)
    assert (rows[0]["stage"], rows[0]["rule"], rows[0]["entry_prob_60m"]) == ("정상", "normal", 0.7)  # v1: 모델 결과가 있으면 보류 아님
    assert (rows[1]["stage"], rows[1]["rule"]) == ("판단 보류", "insufficient_history")           # 모델 결과 없으면 그대로 보류


def test_delta_slot_is_recorded_but_does_not_set_pred():
    """변화량 회귀(nox_delta_reg)는 model_ids에만 남고, 판정 행의 pred_ratio_60m은 직접 회귀(nox_reg) 값이다."""
    p = {**preds("nox_reg", "N6.3-R", **{"1": 85.0}), **preds("nox_delta_reg", "N6.2-R", **{"1": 95.0})}
    v = decide.model_values(p)[("서울|공장|1", "nox", T)]
    assert v["pred_ratio_60m"] == 85.0
    assert v["model_ids"] == {"nox_reg": "N6.3-R", "nox_delta_reg": "N6.2-R"}
    only_delta = decide.model_values(preds("nox_delta_reg", "N6.2-R", **{"1": 95.0}))[("서울|공장|1", "nox", T)]
    assert only_delta["pred_ratio_60m"] is None


def test_slot_kind_uses_suffix():
    assert common.slot_kind("nox_clf") == "clf"
    assert common.slot_kind("sox_delta_reg") == "reg" and common.slot_kind("nox_reg") == "reg"
    with pytest.raises(ValueError):
        common.slot_kind("nox_delta")


def test_primary_reg_selects_delta_slot():
    """rules.json primary_reg로 주 회귀를 변화량 슬롯으로 바꾸면 판정 행 pred_ratio_60m이 그 값이 된다(#106 E 리뷰)."""
    p = {**preds("nox_reg", "N6.3-R", **{"1": 85.0}), **preds("nox_delta_reg", "N6.2-R", **{"1": 95.0})}
    v = decide.model_values(p, {"nox": "nox_delta_reg"})[("서울|공장|1", "nox", T)]
    assert v["pred_ratio_60m"] == 95.0
    assert v["model_ids"] == {"nox_reg": "N6.3-R", "nox_delta_reg": "N6.2-R"}
    rules = {**decide.load_rules(), "primary_reg": {"nox": "nox_delta_reg"}}
    assert decide.primary_reg_slots(rules) == {"nox": "nox_delta_reg", "sox": "sox_reg"}
    rows = decide.decide_rows(rules, [target("1", ratio=60)], p)
    assert rows[0]["pred_ratio_60m"] == 95.0


def test_rules_file_primary_reg_defaults_to_direct():
    assert decide.primary_reg_slots(decide.load_rules()) == {"nox": "nox_reg", "sox": "sox_reg"}


@pytest.mark.parametrize("bad", [{"nox": "sox_reg"}, {"nox": "nox_clf"}, {"nox": "nox_lstm"}])
def test_primary_reg_must_be_same_item_regression(tmp_path, bad):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({**decide.load_rules(), "primary_reg": bad}), encoding="utf-8")
    with pytest.raises(ValueError):
        decide.load_rules(path)
