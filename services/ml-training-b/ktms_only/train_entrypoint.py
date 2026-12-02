"""V4 국내 실측 학습 CLI. 실행 시 고정 Athena Snapshot을 조회한다."""
import argparse
import hashlib
import json
import os
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
import numpy as np
import pandas as pd
from config import MODELS, FEATURE_COLUMNS, PERIODS, TIMEZONE, EMBARGO_MINUTES, GAP_START, GAP_END
from dataset import prepare
from evaluation import validation_points, classification_metrics, regression_metrics
from artifacts import save_artifacts, MODEL_IDS
from shared import monitoring


def _signature(rows, y):
    records = rows[["stack_code", "item_code", "measured_at"]].copy()
    records["label"] = np.asarray(y)
    records["measured_at"] = records.measured_at.map(lambda x: x.isoformat())
    digest = hashlib.sha256()
    for record in records.itertuples(index=False, name=None):
        digest.update((json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
    return digest.hexdigest()


def run(model_id, output_dir, *, batch_size=65536):
    if model_id not in MODELS or model_id not in MODEL_IDS:
        raise ValueError("모델 등록/저장 허용 목록 불일치")
    if version("xgboost") != "3.4.1":
        raise RuntimeError("기존 XGBoost 3.4.1 환경 필요")
    from xgboost import XGBClassifier, XGBRegressor
    cfg = MODELS[model_id]
    root = Path(output_dir).resolve()

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:12]
    parent = root / "ktms-only" / run_id
    monitoring._log_memory(f"{model_id}/prepare_before", include_cgroup=True)
    datasets, metadata = prepare(model_id, batch_size)
    for name, data in datasets.items():
        if tuple(data["X"].columns) != FEATURE_COLUMNS or not data["X"].index.equals(data["y"].index) or not data["X"].index.equals(data["rows"].index):
            raise ValueError("X/y/식별자 대응 오류")
        if cfg["task"] == "classification" and name in ("train", "validation") and data["y"].nunique() != 2:
            raise ValueError(f"{name}: 양성/음성 모두 필요")
    for name in ("train", "validation", "test"):
        audit = metadata["audit"][name]
        print(json.dumps({"model_id": model_id, "split": name, **audit}, ensure_ascii=False), flush=True)
    train = datasets.pop("train")
    if cfg["task"] == "classification":
        model = XGBClassifier(random_state=42, scale_pos_weight=cfg["scale_pos_weight"])
        target = train["y"]
    else:
        model = XGBRegressor(random_state=42)
        target = train["y"] - train["X"]["ratio_pct"]
    if not np.isfinite(np.asarray(target, dtype=float)).all():
        raise ValueError("학습 target에 비유한 값이 있습니다")
    monitoring._log_memory(f"{model_id}/fit_before", include_cgroup=True)
    model.fit(train["X"], target)  # 전체 적격 Train fit 정확히 1회, sample_weight 없음.
    monitoring._log_memory(f"{model_id}/fit_after", include_cgroup=True)
    metrics = {"train": {"rows": len(target), "positive": int(target.eq(1).sum()) if cfg["task"] == "classification" else None}}
    del train, target
    predictions = []
    points = None
    signatures = {}
    for name in ("validation", "test"):
        data = datasets.pop(name)
        monitoring._log_memory(f"{model_id}/{name}_before", include_cgroup=True)
        rows = data["rows"].copy()
        rows["split"] = name
        rows["ratio_pct"] = data["X"]["ratio_pct"].to_numpy()
        rows["label"] = data["y"].to_numpy()
        signatures[name] = _signature(data["rows"], data["y"])
        if cfg["task"] == "classification":
            probability = model.predict_proba(data["X"])[:, list(model.classes_).index(1)]
            if name == "validation":
                points = validation_points(data["y"], probability)
            metrics[name] = classification_metrics(data, probability, points, name)
            rows["probability"] = probability
            rows["prediction"] = probability >= points["f2"]
        else:
            delta = np.asarray(model.predict(data["X"]))
            restored = delta + data["X"]["ratio_pct"].to_numpy(float)
            metrics[name] = regression_metrics(data, restored)
            rows["delta_prediction"] = delta
            rows["prediction"] = restored
        population = metadata["audit"][name]["population_rows"]
        metrics[name]["population_rows"] = population
        metrics[name]["coverage"] = len(rows) / population if population else None
        predictions.append(rows)
        del rows, data
    settings = model.get_params(deep=False)
    metadata.update(model_id=model_id, version_family="V4", candidate="v4-ktms-only", issue=101,
        model_class=type(model).__name__, task=cfg["task"], pollutant=cfg["pollutant"],
        feature_columns=list(FEATURE_COLUMNS), training_source="ktms", synthetic_used=False,
        feature_version="v1", label_version="v1", quality_policy_version="v2",
        xgboost_version=version("xgboost"), sklearn_version=version("scikit-learn"),
        model_settings={k:("nan" if isinstance(v, float) and not np.isfinite(v) else v) for k,v in settings.items()},
        effective_booster_config=json.loads(model.get_booster().save_config()),
        label_column="label_entry_60m" if cfg["task"] == "classification" else "label_ratio_60m",
        training_target="label_entry_60m" if cfg["task"] == "classification" else "label_ratio_60m - ratio_pct",
        prediction_transform={"type": "identity"} if cfg["task"] == "classification" else {"type": "add_feature", "feature": "ratio_pct"},
        inference_contract={"history": "sox-partial-v2" if cfg["partial"] else "complete-6-slots",
                            "missing": "NaN only when proven past history missing" if cfg["partial"] else "forbidden",
                            "offline_partial_approval_column": "partial_history_usable" if cfg["partial"] else None,
                            "requires_future_observations": False,
                            "serving_adapter_review_required": bool(cfg["partial"] or cfg["task"] == "regression")},
        periods_end_exclusive=PERIODS, timezone=TIMEZONE, embargo_minutes=EMBARGO_MINUTES,
        collection_gap={"start": GAP_START, "end": GAP_END, "timezone": TIMEZONE},
        independent_evaluation_reserved_from=GAP_END,
        validation_points=points, classification_threshold=points["f2"] if points else None,
        evaluation_row_sha256=signatures, evaluation_weighted=False, source_weights=None,
        run_id=run_id, evaluation_role="pre-gap temporal holdout; prior repeated use may make this exploratory")
    monitoring._log_memory(f"{model_id}/save_before", include_cgroup=True)
    return save_artifacts(model, model_id, metrics, metadata, parent,
                          evaluation_predictions=pd.concat(predictions, ignore_index=True))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model-id", required=True, choices=tuple(MODELS))
    p.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR"))
    p.add_argument("--batch-size", type=int, default=65536)
    args = p.parse_args(argv)
    if not args.output_dir:
        p.error("로컬 실행에는 --output-dir가 필요합니다")
    return run(args.model_id, args.output_dir, batch_size=args.batch_size)


if __name__ == "__main__":
    main()
