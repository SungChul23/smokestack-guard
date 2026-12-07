"""CatBoost 직접 CO 회귀 학습과 복원 평가."""
import argparse
from importlib.metadata import version
from pathlib import Path

import numpy as np

from .artifacts import save_artifacts
from .config import CATBOOST_VERSION as ALGORITHM_VERSION, FEATURE_COLUMNS, MODELS, MODEL_SETTINGS
from .dataset import REGRESSION, prepare, signature
from .evaluation import evaluate

ALGORITHM = "catboost"


def _target(data, mode):
    return data["y"] - data["X"]["ratio_pct"] if mode == "delta" else data["y"]


def _fit(train, validation, mode):
    from catboost import CatBoostRegressor

    settings = dict(MODEL_SETTINGS)
    absolute_residual = np.abs((train["y"] - train["X"]["ratio_pct"]).to_numpy(dtype=float))
    delta = float(np.quantile(absolute_residual, .90))
    if not np.isfinite(delta) or delta <= 0:
        raise ValueError("Train Persistence 잔차 P90에서 양의 Huber delta를 구할 수 없습니다")
    settings["loss_function"] = f"Huber:delta={delta:.17g}"
    loss_info = {"loss":"Huber","delta_pp":delta,"source":"Train absolute persistence residual",
                 "selection_quantile":.90,"sample_rows":len(absolute_residual),
                 "p50_pp":float(np.quantile(absolute_residual,.50)),
                 "p95_pp":float(np.quantile(absolute_residual,.95)),
                 "p99_pp":float(np.quantile(absolute_residual,.99))}
    model = CatBoostRegressor(**settings)
    model.fit(train["X"], _target(train, mode),
              eval_set=(validation["X"], _target(validation, mode)), verbose=False)
    history = np.asarray(model.get_evals_result()["validation"]["RMSE"], dtype=float)
    trained = int(model.tree_count_)
    if trained != MODEL_SETTINGS["iterations"] or len(history) != trained or not np.isfinite(history).all():
        raise ValueError("CatBoost Validation RMSE 이력 또는 트리 수 오류")
    best = int(np.argmin(history))
    if best + 1 != trained:
        model.shrink(ntree_end=best + 1)
    if model.tree_count_ != best + 1 or tuple(model.feature_names_) != FEATURE_COLUMNS:
        raise ValueError("CatBoost 저장 트리 수·Feature 순서 오류")
    info = {"best_iteration": best, "best_iteration_index_base": 0,
            "trained_tree_count": trained, "tree_count": int(model.tree_count_),
            "validation_rmse": float(history[best]), "early_stopping_rounds": None}
    info["huber"] = loss_info
    return model, info


def _prediction(model, x, selection):
    return model.predict(x, ntree_end=selection["tree_count"], thread_count=4)


def run(model_id, output_dir, input_path):
    if version(ALGORITHM) != ALGORITHM_VERSION:
        raise RuntimeError(f"{ALGORITHM} {ALGORITHM_VERSION} 환경이 필요합니다")
    mode = MODELS[model_id]
    datasets, metadata = prepare(model_id, input_path)
    train = datasets.pop("train")
    print(f"{model_id}: fit 시작, train={len(train['y']):,}", flush=True)
    model, selection = _fit(train, datasets["validation"], mode)
    metrics = {"train": {"rows": len(train["y"])}, "evaluation_role": {"test": "exploratory_previously_seen"}}
    del train
    signatures = {}
    for split, data in datasets.items():
        current = data["X"]["ratio_pct"].to_numpy(dtype=float)
        prediction = np.asarray(_prediction(model, data["X"], selection), dtype=float)
        if mode == "delta":
            prediction = prediction + current
        metrics[split] = evaluate(data["y"], prediction, current)
        signatures[split] = signature(data["rows"], data["y"])

    metadata.update(
        issue=115, version_family="V7", test_role="exploratory_previously_seen",
        serving_adapter={"needs": ["co item routing", "CatBoost regressor support",
                                    "add current ratio_pct once" if mode == "delta" else "identity forecast"]},
        model_id=model_id, algorithm=ALGORITHM, model_class=type(model).__name__,
        task="regression", pollutant="co", training_source="ktms", feature_columns=list(FEATURE_COLUMNS),
        label_column=REGRESSION, training_mode=mode,
        training_target=REGRESSION if mode == "direct" else f"{REGRESSION} - ratio_pct",
        prediction_transform={"type": "identity"} if mode == "direct" else
                             {"type": "add_feature", "feature": "ratio_pct"},
        output_contract={"field": "pred_ratio_60m", "horizon_minutes": 60,
                         "unit": "percent_of_standard", "clipping": False},
        model_settings=model.get_params(), evaluation_cohort_sha256=signatures,
        **{f"{ALGORITHM}_version": ALGORITHM_VERSION},
        **selection,
    )
    return save_artifacts(model, model_id, metrics, metadata, Path(output_dir))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--input-file", required=True)
    args = parser.parse_args()
    if not args.output_dir:
        parser.error("--output-dir 또는 SM_MODEL_DIR가 필요합니다")
    return run(args.model_id, args.output_dir, args.input_file)

