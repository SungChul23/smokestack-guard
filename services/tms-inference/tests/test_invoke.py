"""모델 호출 (T013·T028). 가짜 SageMaker Runtime으로 계약 §2·§3을 본다."""
import io
import json

import pytest

import common
import invoke

RUN = "20261130T1330-abcdef12"
T = "2026-11-30T13:30:00"
SLOTS = {"nox_clf": {"item": "nox", "endpoint": "tms-inference-nox-clf"},
         "sox_reg": {"item": "sox", "endpoint": "tms-inference-sox-reg"}}


def row(i, item="nox", eligible=True, ratio=50.0):
    feats = {c: float(i) for c in common.FEATURE_COLUMNS}
    feats["ratio_lag_150m"] = None
    return {"stack_key": f"서울|공장|{i}", "item": item, "measured_at": T, "status": "ok", "ratio_pct": ratio,
            "inference_eligible": eligible, "features": feats if eligible else None}


class FakeRuntime:
    """요청을 기록하고, 받은 행마다 #100 형식 응답 행을 만든다. errors: 앞에서부터 던질 예외 목록."""

    def __init__(self, errors=None, model_id="N3-C", drop=False, ids=None):
        self.calls, self.errors, self.model_id, self.drop, self.ids = [], list(errors or []), model_id, drop, ids

    def invoke_endpoint(self, EndpointName, ContentType, Accept, Body):
        body = json.loads(Body)
        self.calls.append((EndpointName, body))
        if self.errors:
            raise self.errors.pop(0)
        rows = body["rows"][:-1] if self.drop else body["rows"]
        preds = [{"stack_key": r["stack_key"], "item": r["item"], "as_of": r["as_of"],
                  "model_id": (self.ids[i % len(self.ids)] if self.ids else self.model_id),
                  "entry_prob_60m": 0.3} for i, r in enumerate(rows)]
        return {"Body": io.BytesIO(json.dumps({"predictions": preds}).encode())}


class Throttle(Exception):
    response = {"Error": {"Code": "ThrottlingException"}}


class ModelError(Exception):
    response = {"Error": {"Code": "ModelError"}}


def _features(s3, rows):
    return common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("features", RUN),
                           {"run_id": RUN, "as_of": T, "rows": rows})


def test_no_active_slots_skips(monkeypatch):
    monkeypatch.setenv("SLOTS", "{}")
    out = invoke.handler({"run_id": RUN, "features_uri": "s3://b/never-read"})
    assert out == {"slots": {}, "result": "skipped_no_model"}


def test_slot_config_is_checked():
    ok = {"nox_clf": {"item": "nox", "endpoint": "tms-inference-nox-clf"}}
    assert invoke.active_slots(json.dumps(ok)) == ok
    with pytest.raises(ValueError, match="알 수 없는 슬롯"):
        invoke.active_slots(json.dumps({"co_clf": {"item": "co", "endpoint": "x"}}))
    with pytest.raises(ValueError, match="맞지 않다"):
        invoke.active_slots(json.dumps({"nox_clf": {"item": "sox", "endpoint": "x"}}))


def test_sends_only_item_and_eligible_rows_in_contract_shape(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps(SLOTS))
    rows = [row(1), row(2), row(3, eligible=False), row(4, item="sox")]
    rt = FakeRuntime()
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, rows)}, s3=fake_s3, runtime=rt, sleep=lambda s: None)
    sent = {ep: body for ep, body in rt.calls}
    nox = sent["tms-inference-nox-clf"]
    assert set(nox) == {"rows"}                                                 # #100: 맨 위는 rows만
    assert [r["stack_key"] for r in nox["rows"]] == ["서울|공장|1", "서울|공장|2"]  # 항목·추론 조건만
    assert nox["rows"][0]["as_of"] == T + "+09:00"                              # 시간대 포함
    assert nox["rows"][0]["feature_valid"] is True and nox["rows"][0]["inference_eligible"] is True
    assert set(nox["rows"][0]) == {"stack_key", "item", "as_of", "feature_valid", "inference_eligible", "features"}
    assert list(nox["rows"][0]["features"]) == common.FEATURE_COLUMNS          # 이름 붙은 22개
    assert nox["rows"][0]["features"]["ratio_lag_150m"] is None                 # 없는 값은 null
    assert [r["stack_key"] for r in sent["tms-inference-sox-reg"]["rows"]] == ["서울|공장|4"]
    assert out["result"] == "ok" and out["slots"]["nox_clf"]["rows"] == 2
    saved = common.get_json(fake_s3, *common.split_uri(out["slots"]["nox_clf"]["uri"]))
    assert out["slots"]["nox_clf"]["uri"].endswith("gold/predictions/dt=2026-11-30/20261130T1330-abcdef12/nox_clf.json")
    assert saved["model_id"] == "N3-C" and len(saved["predictions"]) == 2
    assert saved["predictions"][0]["measured_at"] == T  # 우리 키로 되돌림


def test_chunks_of_500(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps({"nox_clf": SLOTS["nox_clf"]}))
    rt = FakeRuntime()
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, [row(i) for i in range(1203)])},
                         s3=fake_s3, runtime=rt, sleep=lambda s: None)
    assert [len(b["rows"]) for _, b in rt.calls] == [500, 500, 203]
    assert out["slots"]["nox_clf"]["rows"] == 1203


def test_retries_transient_errors_then_succeeds(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps({"nox_clf": SLOTS["nox_clf"]}))
    waits = []
    rt = FakeRuntime(errors=[Throttle(), Throttle()])
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, [row(1)])}, s3=fake_s3, runtime=rt,
                         sleep=waits.append)
    assert out["slots"]["nox_clf"]["status"] == "ok" and len(rt.calls) == 3 and waits == [2, 4]


def test_failed_slot_does_not_stop_others(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps(SLOTS))

    class Mixed(FakeRuntime):
        def invoke_endpoint(self, EndpointName, **kw):
            if EndpointName == "tms-inference-nox-clf":
                raise ModelError("inference.py 오류")  # 일시 오류가 아니라 다시 시도하지 않음
            return super().invoke_endpoint(EndpointName, **kw)

    rows = [row(1), row(2, item="sox")]
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, rows)}, s3=fake_s3, runtime=Mixed(),
                         sleep=lambda s: None)
    assert out["slots"]["nox_clf"]["status"] == "failed" and "ModelError" in out["slots"]["nox_clf"]["error"]
    assert out["slots"]["sox_reg"]["status"] == "ok" and out["result"] == "partial"


def test_response_row_mismatch_fails_slot(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps({"nox_clf": SLOTS["nox_clf"]}))
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, [row(1), row(2)])}, s3=fake_s3,
                         runtime=FakeRuntime(drop=True), sleep=lambda s: None)
    assert out["slots"]["nox_clf"]["status"] == "failed" and "응답 행" in out["slots"]["nox_clf"]["error"]
    assert out["result"] == "failed"


def test_missing_or_mixed_model_id_fails_slot():
    sent = [{"stack_key": "a", "item": "nox", "as_of": T + "+09:00"}, {"stack_key": "b", "item": "nox", "as_of": T + "+09:00"}]
    with pytest.raises(invoke.SlotError, match="predictions"):
        invoke.check_response({"model_id": "x"}, sent)
    with pytest.raises(invoke.SlotError, match="model_id"):
        invoke.check_response({"predictions": [{**r, "model_id": None} for r in sent]}, sent)
    with pytest.raises(invoke.SlotError, match="model_id"):
        invoke.check_response({"predictions": [{**sent[0], "model_id": "A"}, {**sent[1], "model_id": "B"}]}, sent)


def test_classification_slot_sends_only_below_90(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps({"nox_clf": SLOTS["nox_clf"], "nox_reg": {"item": "nox", "endpoint": "tms-inference-nox-reg"}}))
    rt = FakeRuntime()
    rows = [row(1, ratio=89.9), row(2, ratio=90.0), row(3, ratio=120.0)]
    invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, rows)}, s3=fake_s3, runtime=rt, sleep=lambda s: None)
    sent = {ep: [r["stack_key"] for r in b["rows"]] for ep, b in rt.calls}
    assert sent["tms-inference-nox-clf"] == ["서울|공장|1"]                     # 분류: 90 미만만
    assert sent["tms-inference-nox-reg"] == ["서울|공장|1", "서울|공장|2", "서울|공장|3"]  # 회귀: 전부


def test_slot_without_rows_is_skipped(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps(SLOTS))
    rt = FakeRuntime()
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, [row(1)])}, s3=fake_s3, runtime=rt,
                         sleep=lambda s: None)
    assert out["slots"]["sox_reg"] == {"status": "skipped", "rows": 0, "reason": "no_eligible_rows"}
    assert out["result"] == "ok" and len(rt.calls) == 1


def partial_row(i):
    r = row(i, item="sox", eligible=False)
    r["features"] = {c: float(i) for c in common.FEATURE_COLUMNS}
    r["features"]["ratio_lag_90m"] = None
    r["history"] = [{"as_of": T + "+09:00"}, {"as_of": "x"}, {"as_of": "y"}, None, {"as_of": "z"}, {"as_of": "w"}]
    return r


def test_partial_rows_go_only_to_sox_clf_in_separate_batch(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps({"sox_clf": {"item": "sox", "endpoint": "tms-inference-sox-clf"},
                                            "sox_reg": {"item": "sox", "endpoint": "tms-inference-sox-reg"}}))
    rt = FakeRuntime(model_id="S3-C")
    rows = [row(1, item="sox"), partial_row(2)]
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, rows)}, s3=fake_s3, runtime=rt, sleep=lambda s: None)
    batches = [(ep, [(r["stack_key"], r["feature_valid"], "history" in r) for r in b["rows"]]) for ep, b in rt.calls]
    assert batches == [("tms-inference-sox-clf", [("서울|공장|1", True, False)]),       # 완전 이력 묶음
                       ("tms-inference-sox-clf", [("서울|공장|2", False, True)]),       # 부분 이력 묶음 (따로)
                       ("tms-inference-sox-reg", [("서울|공장|1", True, False)])]       # 회귀에는 부분 이력 안 감
    assert rt.calls[1][1]["rows"][0]["features"]["ratio_lag_90m"] is None and rt.calls[1][1]["rows"][0]["inference_eligible"] is False
    info = out["slots"]["sox_clf"]
    assert (info["status"], info["rows"], info["partial_rows"], info["partial_status"]) == ("ok", 1, 1, "ok")
    assert len(common.get_json(fake_s3, *common.split_uri(info["uri"]))["predictions"]) == 2


def test_partial_batch_failure_keeps_complete_results(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps({"sox_clf": {"item": "sox", "endpoint": "tms-inference-sox-clf"}}))

    class FailPartial(FakeRuntime):
        def invoke_endpoint(self, EndpointName, Body, **kw):
            if any("history" in r for r in json.loads(Body)["rows"]):
                raise ModelError("history 검사 실패")
            return super().invoke_endpoint(EndpointName, Body=Body, **kw)

    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, [row(1, item="sox"), partial_row(2)])},
                         s3=fake_s3, runtime=FailPartial(model_id="S3-C"), sleep=lambda s: None)
    info = out["slots"]["sox_clf"]
    assert info["status"] == "ok" and info["partial_status"] == "failed" and "history" in info["partial_error"]
    assert len(common.get_json(fake_s3, *common.split_uri(info["uri"]))["predictions"]) == 1


def test_delta_reg_slot_sends_regression_rows_in_parallel(fake_s3, monkeypatch):
    """변화량 슬롯도 회귀처럼 90% 이상 행까지 보낸다(분류만 90 미만). 6슬롯이 각자 엔드포인트로 호출된다."""
    six = {s: {"item": common.SLOTS[s], "endpoint": "tms-inference-" + s.replace("_", "-")} for s in common.SLOTS}
    monkeypatch.setenv("SLOTS", json.dumps(six))
    rows = [row(1, ratio=95.0), row(2, ratio=50.0), row(3, item="sox")]
    rt = FakeRuntime()
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, rows)}, s3=fake_s3, runtime=rt,
                         sleep=lambda s: None)
    assert set(out["slots"]) == set(common.SLOTS) and out["result"] == "ok"
    assert out["slots"]["nox_delta_reg"]["rows"] == 2 and out["slots"]["nox_clf"]["rows"] == 1
    assert {e for e, _ in rt.calls} == {v["endpoint"] for v in six.values()}
