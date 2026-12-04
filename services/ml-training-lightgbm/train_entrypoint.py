"""V5.0 LightGBM 학습 진입점."""
import argparse
from datetime import datetime, timezone
from importlib.metadata import version
import json
import os
from pathlib import Path
from uuid import uuid4

from artifacts import MODEL_IDS, save_artifacts
from config import FEATURE_COLUMNS, LIGHTGBM_VERSION, MODELS, MODEL_VERSION, STOPPING_ROUNDS
from dataset import prepare
from evaluation import evaluate_split, signature
from legacy import load


def run(model_id, output_dir, *, batch_size=65536, input_path=None,
        normalized_silver_confirmed=False):
    if model_id not in MODELS or model_id not in MODEL_IDS:
        raise ValueError("모델 등록/저장 허용 목록 불일치")
    if version("lightgbm") != LIGHTGBM_VERSION:
        raise RuntimeError(f"LightGBM {LIGHTGBM_VERSION} 환경 필요")
    from lightgbm import LGBMClassifier, early_stopping
    import pandas as pd

    cfg = MODELS[model_id]
    log_memory = load("monitoring")._log_memory
    log_memory(f"{model_id}/prepare_before", include_cgroup=True)
    datasets, metadata, catalogs = prepare(
        model_id, input_path, normalized_silver_confirmed, batch_size
    )
    for name, data in datasets.items():
        frame, labels, rows = data["X"], data["y"], data["rows"]
        if tuple(frame.columns) != FEATURE_COLUMNS or frame.empty:
            raise ValueError(f"{name}: Feature 순서 오류 또는 비어 있는 데이터")
        if not frame.index.equals(labels.index) or not frame.index.equals(rows.index):
            raise ValueError(f"{name}: X/y/식별자 대응 오류")
        if not labels.isin((0, 1)).all() or (name != "test" and labels.nunique() != 2):
            raise ValueError(f"{name}: 분류 Label 계약 불일치")
        print(json.dumps({"model_id": model_id, "split": name, **metadata["audit"][name]},
                         ensure_ascii=False), flush=True)
    del data, frame, labels, rows

    train = datasets.pop("train")
    validation = datasets["validation"]
    model = LGBMClassifier(
        boosting_type="gbdt", objective="binary", n_estimators=300,
        learning_rate=0.05, num_leaves=31, max_depth=6, min_child_samples=50,
        scale_pos_weight=cfg["scale_pos_weight"], random_state=42, n_jobs=4, metric="None",
    )
    log_memory(f"{model_id}/fit_before", include_cgroup=True)
    model.fit(train["X"], train["y"], eval_set=[(validation["X"], validation["y"])],
              eval_metric="average_precision",
              callbacks=[early_stopping(stopping_rounds=STOPPING_ROUNDS, first_metric_only=True)])
    log_memory(f"{model_id}/fit_after", include_cgroup=True)
    best_iteration = int(model.best_iteration_)
    positive = list(model.classes_).index(1)
    metrics = {"train": {"rows": len(train["y"]), "positive": int(train["y"].eq(1).sum())}}
    del validation, train

    predictions, signatures = [], {}
    points = None
    for name in ("validation", "test"):
        data = datasets.pop(name)
        log_memory(f"{model_id}/{name}_before", include_cgroup=True)
        probability = model.predict_proba(data["X"], num_iteration=best_iteration)[:, positive]
        metrics[name], points = evaluate_split(
            cfg["source"], name, data, probability, points,
            metadata["audit"][name]["population_rows"], catalogs.pop(name, None),
        )
        rows = data["rows"].copy()
        signatures[name] = signature(rows, data["y"])
        rows["split"] = name
        rows["ratio_pct"] = data["X"]["ratio_pct"].to_numpy()
        rows["label"] = data["y"].to_numpy()
        rows["probability"] = probability
        rows["prediction"] = probability >= points["f2"]
        predictions.append(rows)
        del data, rows, probability

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:12]
    parent = Path(output_dir).resolve() / run_id
    metadata.update(
        model_id=model_id, version_family="V5", model_version=MODEL_VERSION, issue=103,
        candidate="lightgbm-algorithm-comparison", baseline_reference=cfg["baseline"],
        algorithm="lightgbm", lightgbm_version=LIGHTGBM_VERSION, sklearn_version=version("scikit-learn"),
        model_class=type(model).__name__, task="classification", pollutant=cfg["pollutant"],
        feature_columns=list(FEATURE_COLUMNS), training_source=cfg["source"], synthetic_used=False,
        feature_version="v1", label_version="v1", quality_policy_version="v2",
        model_settings=model.get_params(deep=False), best_iteration=best_iteration,
        early_stopping={"split": "validation", "metric": "average_precision", "rounds": STOPPING_ROUNDS},
        label_column="label_entry_60m", training_target="label_entry_60m",
        prediction_transform={"type": "identity"},
        inference_contract={
            "history": "sox-partial-v2" if cfg["source"] == "tw_cems" else "complete-6-slots",
            "missing": "NaN only when proven past history missing" if cfg["source"] == "tw_cems" else "forbidden",
            "offline_partial_approval_column": None, "requires_future_observations": False,
            "serving_adapter_review_required": True,
        },
        validation_points=points, classification_threshold=points["f2"],
        evaluation_row_sha256=signatures, evaluation_weighted=False, source_weights=None,
        evaluation_comparison="Compare on identical source, row identifiers and labels; "
                              "different evaluation data do not support a direct comparison.",
        run_id=run_id,
    )
    log_memory(f"{model_id}/save_before", include_cgroup=True)
    return save_artifacts(model, model_id, metrics, metadata, parent,
                          evaluation_predictions=pd.concat(predictions, ignore_index=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR"))
    parser.add_argument("--input", default=os.environ.get("SM_CHANNEL_TRAIN"))
    parser.add_argument("--confirm-normalized-silver", choices=("true", "false"), default="false")
    parser.add_argument("--batch-size", type=int, default=65536)
    args = parser.parse_args(argv)
    if not args.output_dir:
        parser.error("--output-dir 또는 SM_MODEL_DIR가 필요합니다")
    return run(args.model_id, args.output_dir, batch_size=args.batch_size,
               input_path=args.input, normalized_silver_confirmed=args.confirm_normalized_silver == "true")


if __name__ == "__main__":
    main()

