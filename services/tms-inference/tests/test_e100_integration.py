"""E의 추론 코드(PR #100 inference.py) + 실제 모델로 invoke → decide를 잇는 연결 시험 (T043).

모델 파일과 E 코드는 저장소 밖에 있어 환경 변수가 있을 때만 돈다.
    E_INFERENCE_DIR=<inference.py가 있는 폴더>
    E_MODELS='{"nox_clf": "<N3-C 폴더>", "sox_clf": "<S3-C 폴더>", "nox_reg": "<N1-R 폴더>"}'
    E_FEATURES=<피처 파일(gold/features 모양 JSON)>
엔드포인트 대신 E의 input_fn → predict_fn → output_fn을 그대로 부른다(SageMaker 컨테이너가 하는 일).
"""
import importlib.util
import io
import json
import os

import pytest

import common
import decide
import invoke
import save

pytestmark = pytest.mark.skipif(not os.environ.get("E_INFERENCE_DIR"), reason="E_INFERENCE_DIR가 없어 건너뛴다")


class LocalEndpoints:
    def __init__(self, e_dir, models):
        spec = importlib.util.spec_from_file_location("e_inference", os.path.join(e_dir, "inference.py"))
        self.E = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.E)
        self.models = {f"tms-inference-{slot.replace('_', '-')}": self.E.model_fn(d) for slot, d in models.items()}
        self.calls = []

    def invoke_endpoint(self, EndpointName, ContentType, Accept, Body):
        self.calls.append((EndpointName, len(json.loads(Body)["rows"])))
        E, m = self.E, self.models[EndpointName]
        out = E.output_fn(E.predict_fn(E.input_fn(Body.decode("utf-8"), ContentType), m), Accept)
        return {"Body": io.BytesIO(out.encode("utf-8"))}


def test_invoke_then_decide_with_real_models(fake_s3, monkeypatch, tmp_path):
    models = json.loads(os.environ["E_MODELS"])
    slots = {s: {"item": common.SLOTS[s], "endpoint": f"tms-inference-{s.replace('_', '-')}"} for s in models}
    monkeypatch.setenv("SLOTS", json.dumps(slots))
    features = json.load(open(os.environ["E_FEATURES"], encoding="utf-8"))
    run_id = common.make_run_id(__import__("datetime").datetime.fromisoformat(features["as_of"]), "integration")
    f_uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("features", run_id),
                            {"run_id": run_id, "as_of": features["as_of"], "rows": features["rows"]})
    rt = LocalEndpoints(os.environ["E_INFERENCE_DIR"], models)

    out = invoke.handler({"run_id": run_id, "features_uri": f_uri}, s3=fake_s3, runtime=rt, sleep=lambda s: None)
    assert out["result"] == "ok", out
    for slot, info in out["slots"].items():
        body = common.get_json(fake_s3, *common.split_uri(info["uri"]))
        assert info["rows"] + info.get("partial_rows", 0) == len(body["predictions"]) > 0
        assert info.get("partial_status", "ok") == "ok", info
        assert all(p["measured_at"] == features["as_of"] and p["shap"]["status"] == "available" for p in body["predictions"])
        cohorts = __import__("collections").Counter(p["history_cohort"] for p in body["predictions"])
        print(slot, info["model_id"], info["rows"], "rows", dict(cohorts), [c for c in rt.calls if c[0].endswith(slot.replace("_", "-"))])

    # 실제 응답 → ml.prediction·ml.explanation 행 변환
    bodies = {slot: common.get_json(fake_s3, *common.split_uri(i["uri"])) for slot, i in out["slots"].items()}
    preds, expl = save.prediction_rows(bodies)
    assert len(preds) == sum(len(b["predictions"]) for b in bodies.values())
    assert {p["contribution_unit"] for p in preds if p["slot"].endswith("clf")} == {"log_odds"}
    assert all(len(rows) == 3 * sum(1 for p in preds if p["slot"] == slot) for slot, rows in expl.items())
    assert all(e["value_unit"] for rows in expl.values() for e in rows)
    print("prediction rows", len(preds), "| explanation rows", sum(map(len, expl.values())),
          "| units", sorted({p["contribution_unit"] for p in preds}), "| cohorts", sorted({p["history_cohort"] for p in preds}))

    # 모델 규칙을 더한 규칙 파일(시험용)로 판정: 확률·예측값이 실제로 판정에 쓰이는지
    rules = json.loads(decide.RULES_PATH.read_text(encoding="utf-8"))
    rules["version"] = "integration"
    rules["rules"].insert(3, {"name": "model_entry", "when": {"prob_gte": 0.3}, "stage": "위험"})
    rules["rules"].insert(4, {"name": "model_ratio_warn", "when": {"pred_gte": 80, "pred_lt": 90}, "stage": "경고"})
    rp = tmp_path / "rules.json"
    rp.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")
    d = decide.handler({"run_id": run_id, "features_uri": f_uri, "slots": out["slots"]}, s3=fake_s3, rules_path=rp)
    rows = common.get_json(fake_s3, *common.split_uri(d["decisions_uri"]))["rows"]
    assert len(rows) == len(features["rows"])
    with_prob = [r for r in rows if r["entry_prob_60m"] is not None]
    with_pred = [r for r in rows if r["pred_ratio_60m"] is not None]
    assert with_prob and with_pred
    print("stage_counts", d["stage_counts"], "| 확률 있는 행", len(with_prob), "| 예측값 있는 행", len(with_pred))
    print("rules hit", sorted({r["rule"] for r in rows}))
