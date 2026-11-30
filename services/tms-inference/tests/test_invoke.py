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


def row(i, item="nox", eligible=True):
    feats = {c: float(i) for c in common.FEATURE_COLUMNS}
    feats["ratio_lag_150m"] = None
    return {"stack_key": f"서울|공장|{i}", "item": item, "measured_at": T, "status": "ok", "ratio_pct": 50.0,
            "inference_eligible": eligible, "features": feats if eligible else None}


class FakeRuntime:
    """요청을 기록하고, 받은 행마다 응답 행을 만든다. errors: 앞에서부터 던질 예외 목록."""

    def __init__(self, errors=None, model_id="N3-C", drop=False):
        self.calls, self.errors, self.model_id, self.drop = [], list(errors or []), model_id, drop

    def invoke_endpoint(self, EndpointName, ContentType, Accept, Body):
        body = json.loads(Body)
        self.calls.append((EndpointName, body))
        if self.errors:
            raise self.errors.pop(0)
        rows = body["rows"][:-1] if self.drop else body["rows"]
        preds = [{"stack_key": r["stack_key"], "item": r["item"], "measured_at": r["measured_at"],
                  "entry_prob_60m": 0.3} for r in rows]
        return {"Body": io.BytesIO(json.dumps({"model_id": self.model_id, "predictions": preds}).encode())}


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
    assert nox["slot"] == "nox_clf" and nox["as_of"] == T
    assert [r["stack_key"] for r in nox["rows"]] == ["서울|공장|1", "서울|공장|2"]  # 항목·추론 조건만
    assert list(nox["rows"][0]["features"]) == common.FEATURE_COLUMNS          # 이름 붙은 22개
    assert nox["rows"][0]["features"]["ratio_lag_150m"] is None                 # 없는 값은 null
    assert [r["stack_key"] for r in sent["tms-inference-sox-reg"]["rows"]] == ["서울|공장|4"]
    assert out["result"] == "ok" and out["slots"]["nox_clf"]["rows"] == 2
    saved = common.get_json(fake_s3, *common.split_uri(out["slots"]["nox_clf"]["uri"]))
    assert out["slots"]["nox_clf"]["uri"].endswith("gold/predictions/dt=2026-11-30/20261130T1330-abcdef12/nox_clf.json")
    assert saved["model_id"] == "N3-C" and len(saved["predictions"]) == 2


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


def test_missing_model_id_fails_slot():
    with pytest.raises(invoke.SlotError, match="model_id"):
        invoke.check_response({"predictions": []}, [])


def test_slot_without_rows_is_skipped(fake_s3, monkeypatch):
    monkeypatch.setenv("SLOTS", json.dumps(SLOTS))
    rt = FakeRuntime()
    out = invoke.handler({"run_id": RUN, "features_uri": _features(fake_s3, [row(1)])}, s3=fake_s3, runtime=rt,
                         sleep=lambda s: None)
    assert out["slots"]["sox_reg"] == {"status": "skipped", "rows": 0, "reason": "no_eligible_rows"}
    assert out["result"] == "ok" and len(rt.calls) == 1
