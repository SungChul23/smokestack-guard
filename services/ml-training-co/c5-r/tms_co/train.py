"""CatBoost 직접 CO 회귀 학습과 복원 평가."""
import argparse
import json
from importlib.metadata import version
from pathlib import Path

import numpy as np

from .artifacts import save_artifacts
from .config import CATBOOST_VERSION as ALGORITHM_VERSION, FEATURE_COLUMNS, MODELS, MODEL_SETTINGS
from .dataset import REGRESSION, prepare, signature
from .evaluation import evaluate

ALGORITHM = "catboost"



def _target_audit(datasets):
    audit = {}
    for split, data in datasets.items():
        y = data["y"].to_numpy(dtype=float)
        bad = ~np.isfinite(y) | (y < 0)
        examples = data["rows"].loc[bad, ["stack_code","item_code","measured_at"]].head(10)
        examples = examples.assign(measured_at=examples.measured_at.astype(str),
                                   label_ratio_60m=data["y"].loc[examples.index])
        audit[split] = {"rows":len(y), "minimum":float(y.min()), "negative_rows":int((y<0).sum()),
                        "outside_log1p_domain_rows":int((y<=-1).sum()), "nonfinite_rows":int((~np.isfinite(y)).sum()),
                        "examples":examples.to_dict("records")}
    return audit


def _fit(train, validation):
    from catboost import CatBoostRegressor

    model = CatBoostRegressor(**MODEL_SETTINGS)
    model.fit(train["X"], np.log1p(train["y"]),
              eval_set=(validation["X"], np.log1p(validation["y"])), verbose=False)
    truth = validation["y"].to_numpy(dtype=float)
    with np.errstate(over="raise", invalid="raise"):
        history = np.array([np.sqrt(np.mean(np.square(np.expm1(values) - truth)))
                            for values in model.staged_predict(validation["X"], eval_period=1, thread_count=4)])
    trained = int(model.tree_count_)
    if trained != MODEL_SETTINGS["iterations"] or len(history) != trained or not np.isfinite(history).all():
        raise ValueError("CatBoost 복원 Validation RMSE 또는 트리 수 오류")
    best = int(np.argmin(history))
    if best + 1 != trained:
        model.shrink(ntree_end=best + 1)
    if model.tree_count_ != best + 1 or tuple(model.feature_names_) != FEATURE_COLUMNS:
        raise ValueError("CatBoost 저장 트리 수·Feature 순서 오류")
    info = {"best_iteration": best, "best_iteration_index_base": 0,
            "trained_tree_count": trained, "tree_count": int(model.tree_count_),
            "validation_rmse": float(history[best]), "early_stopping_rounds": None,
            "validation_selection_scale": "original_ratio_pct_after_expm1"}
    return model, info


def _prediction(model, x, selection):
    with np.errstate(over="raise", invalid="raise"):
        ratio = np.expm1(model.predict(x, ntree_end=selection["tree_count"], thread_count=4))
    if not np.isfinite(ratio).all():
        raise ValueError("expm1 복원 예측에 비유한 값이 있습니다")
    return ratio


def run(model_id, output_dir, input_path):
    if version(ALGORITHM) != ALGORITHM_VERSION:
        raise RuntimeError(f"{ALGORITHM} {ALGORITHM_VERSION} 환경이 필요합니다")
    mode = MODELS[model_id]
    datasets, metadata = prepare(model_id, input_path)
    target_audit = _target_audit(datasets)
    if any(x["negative_rows"] or x["nonfinite_rows"] for x in target_audit.values()):
        path = Path(output_dir) / model_id
        path.mkdir(parents=True, exist_ok=False)
        with (path / "metrics.json").open("x", encoding="utf-8") as stream:
            json.dump({"status":"blocked_target_domain","target_precheck":target_audit},stream,ensure_ascii=False,indent=2)
        print(f"{model_id}: negative or non-finite target; fit skipped", flush=True)
        return None
    train = datasets.pop("train")
    print(f"{model_id}: fit 시작, train={len(train['y']):,}", flush=True)
    model, selection = _fit(train, datasets["validation"])
    metrics = {"train": {"rows": len(train["y"]), "target_precheck": target_audit}, "evaluation_role": {"test": "exploratory_previously_seen"}}
    del train
    signatures = {}
    for split, data in datasets.items():
        current = data["X"]["ratio_pct"].to_numpy(dtype=float)
        prediction = np.asarray(_prediction(model, data["X"], selection), dtype=float)
        metrics[split] = evaluate(data["y"], prediction, current)
        metrics[split]["restored_negative_prediction_rows"] = int((prediction < 0).sum())
        signatures[split] = signature(data["rows"], data["y"])

    metadata.update(
        issue=115, version_family="V7", test_role="exploratory_previously_seen",
        serving_adapter={"needs": ["co item routing", "CatBoost regressor support",
                                    "apply expm1 exactly once; no clipping"]},
        model_id=model_id, algorithm=ALGORITHM, model_class=type(model).__name__,
        task="regression", pollutant="co", training_source="ktms", feature_columns=list(FEATURE_COLUMNS),
        label_column=REGRESSION, training_mode=mode,
        training_target="log1p(label_ratio_60m)", prediction_transform={"type": "expm1"},
        output_contract={"field": "pred_ratio_60m", "horizon_minutes": 60,
                         "unit": "percent_of_standard", "clipping": False},
        model_settings=model.get_params(), evaluation_cohort_sha256=signatures,
        **{f"{ALGORITHM}_version": ALGORITHM_VERSION},
        **selection,
    )
    from joblib import load

    paths = save_artifacts(model, model_id, metrics, metadata, Path(output_dir))
    reloaded = load(paths["model"])
    for data in datasets.values():
        np.testing.assert_array_equal(_prediction(reloaded, data["X"], selection),
                                      _prediction(model, data["X"], selection))
    print(f"{model_id}: saved predictions verified", flush=True)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--input-file", required=True)
    args = parser.parse_args()
    if not args.output_dir:
        parser.error("--output-dir 또는 SM_MODEL_DIR가 필요합니다")
    return run(args.model_id, args.output_dir, args.input_file)

