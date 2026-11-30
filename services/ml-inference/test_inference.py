"""AWS/학습 없이 임시 아티팩트와 더미 모델로만 검사한다."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import joblib
import numpy as np
import inference as api


class DummyClassifier:
    n_features_in_ = 22
    feature_names_in_ = np.array(api.FEATURE_COLUMNS)
    classes_ = np.array([1, 0])  # classes_ 위치로 양성 확률을 찾아야 한다.

    def predict_proba(self, x):
        return np.tile([0.7, 0.3], (len(x), 1))


class DummyRegressor:
    n_features_in_ = 22
    feature_names_in_ = np.array(api.FEATURE_COLUMNS)

    def predict(self, x):
        return np.repeat(105.5, len(x))


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "weights-A" / "N2-C"
        self.folder.mkdir(parents=True)
        self.meta = {"model_id": "N2-C", "model_version": "V2", "pollutant": "nox",
                     "feature_columns": list(api.FEATURE_COLUMNS), "classification_threshold": 0.6}
        self.metrics = {"validation": {"threshold": 0.6}}
        self.write()

    def write(self, model=None):
        joblib.dump(model or DummyClassifier(), self.folder / "model.joblib")
        for name, obj in (("metadata.json", self.meta), ("metrics.json", self.metrics)):
            (self.folder / name).write_text(json.dumps(obj), encoding="utf-8")

    def request(self):
        return {"model_id": self.meta["model_id"], "rows": [
            {"stack_key": "dummy|stack", "item": "nox", "as_of": "2026-11-30T12:30:00+09:00",
             "features": {c: float(i) for i, c in reversed(list(enumerate(api.FEATURE_COLUMNS)))}}]}

    def test_classifier_roundtrip_and_order(self):
        m = api.model_fn(self.root)
        data = api.input_fn(json.dumps(self.request()), "application/json; charset=utf-8")
        self.assertEqual(list(data["X"].iloc[0]), list(range(22)))
        out = json.loads(api.output_fn(api.predict_fn(data, m), "application/json"))
        self.assertEqual(out["predictions"][0]["entry_prob_60m"], 0.7)
        self.assertEqual(out["predictions"][0]["entry_pred_60m"], 1)

    def test_v2_threshold_and_unknown_version(self):
        self.meta.pop("classification_threshold")
        self.meta.pop("model_version")
        self.meta.update(model_id="N3-C", validation_points={"f2": 0.6})
        self.metrics = {"validation": {"all": {"threshold": 0.6}}}
        self.write()
        m = api.model_fn(self.root)
        self.assertEqual(m["threshold"], 0.6)
        self.assertIsNone(m["model_version"])

    def test_regression(self):
        self.meta.update(model_id="N1-R", task="regression")
        self.meta.pop("classification_threshold")
        self.metrics = {"validation": {"mae": 1.2}}
        self.write(DummyRegressor())
        result = api.predict_fn(api.input_fn(json.dumps(self.request()), "application/json"), api.model_fn(self.root))
        self.assertEqual(result["predictions"][0]["pred_ratio_60m"], 105.5)

    def test_missing_files_and_ambiguous_models(self):
        (self.folder / "metrics.json").unlink()
        with self.assertRaises(FileNotFoundError): api.model_fn(self.root)
        self.write()
        joblib.dump(DummyClassifier(), self.root / "model.joblib")
        with self.assertRaises(ValueError): api.model_fn(self.root)

    def test_model_id_and_features(self):
        for field, bad in (("model_id", "unknown"), ("feature_columns", list(reversed(api.FEATURE_COLUMNS)))):
            original = self.meta[field]
            self.meta[field] = bad
            self.write()
            with self.assertRaises(ValueError): api.model_fn(self.root)
            self.meta[field] = original
        self.write()
        with patch.dict("os.environ", {"EXPECTED_MODEL_ID": "S3-C"}):
            with self.assertRaises(ValueError): api.model_fn(self.root)

    def test_threshold_missing_or_conflicting(self):
        self.metrics["validation"]["threshold"] = 0.5
        self.write()
        with self.assertRaises(ValueError): api.model_fn(self.root)
        self.meta.pop("classification_threshold")
        self.metrics = {}
        self.write()
        with self.assertRaises(ValueError): api.model_fn(self.root)

    def test_invalid_inputs(self):
        for value in (None, "1", True, float("inf")):
            req = self.request()
            req["rows"][0]["features"]["ratio_pct"] = value
            with self.assertRaises(ValueError): api.input_fn(json.dumps(req), "application/json")
        req = self.request()
        del req["rows"][0]["features"]["ratio_pct"]
        with self.assertRaises(ValueError): api.input_fn(json.dumps(req), "application/json")
        with self.assertRaises(ValueError): api.input_fn('{"rows":[],"rows":[]}', "application/json")
        with self.assertRaises(ValueError): api.input_fn('{}', "text/csv")

    def test_time_duplicates_and_wrong_endpoint(self):
        req = self.request()
        req["rows"][0]["as_of"] = "2026-11-30 12:30"
        with self.assertRaises(ValueError): api.input_fn(json.dumps(req), "application/json")
        req = self.request()
        req["rows"].append(req["rows"][0])
        with self.assertRaises(ValueError): api.input_fn(json.dumps(req), "application/json")
        req = self.request()
        req["model_id"] = "S3-C"
        with self.assertRaises(ValueError):
            api.predict_fn(api.input_fn(json.dumps(req), "application/json"), api.model_fn(self.root))

    def test_multirow_and_feature_mismatch(self):
        req = self.request()
        req["rows"].append(dict(req["rows"][0], stack_key="other"))
        data = api.input_fn(json.dumps(req), "application/json")
        m = api.model_fn(self.root)
        self.assertEqual(len(api.predict_fn(data, m)["predictions"]), 2)
        data["X"] = data["X"].iloc[:, ::-1]
        with self.assertRaises(ValueError): api.predict_fn(data, m)


if __name__ == "__main__":
    unittest.main()
