"""LightGBM 직접·변화량 회귀를 위한 독립 SageMaker 진입점."""
import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd

from .artifacts import MODEL_IDS, save_artifacts
from .config import CEMS_INPUT_URI, FEATURE_COLUMNS, LIGHTGBM_VERSION, MODELS, MODEL_SETTINGS, STOPPING_ROUNDS
from .domestic import config as domestic_config, dataset as domestic
from .evaluation import evaluate
from .taiwan import dataset as taiwan

KEY = ["stack_code", "item_code", "measured_at"]
LABEL = "label_ratio_60m"


def _data(model_id, input_path):
    pollutant, source, _ = MODELS[model_id]
    if source == "ktms":
        data, meta = domestic.prepare("N4.1-R")
        meta.update(timezone=domestic_config.TIMEZONE,
                    periods_end_exclusive=domestic_config.PERIODS, embargo_minutes=60)
        return data, meta, "N4.1-R"
    if not input_path:
        raise ValueError("대만 CEMS 입력 채널이 필요합니다")
    data, meta = taiwan.prepare_datasets(input_path, "regression", pollutant)
    meta["source_s3_uri"] = CEMS_INPUT_URI
    return data, meta, "S1-R"


def _validate_split(split, data, pollutant):
    x, y, rows = data["X"], data["y"], data["rows"]
    if (x.empty or tuple(x.columns) != FEATURE_COLUMNS or not x.index.equals(y.index)
            or not x.index.equals(rows.index) or rows.duplicated(KEY).any()
            or not rows.item_code.eq(pollutant).all()):
        raise ValueError(f"{split}: 평가 코호트, Feature 순서 또는 행 대응 오류")
    if not np.isfinite(x.to_numpy(dtype=float)).all() or not np.isfinite(y.to_numpy(dtype=float)).all():
        raise ValueError(f"{split}: 적격 회귀 데이터에 비유한 값이 있습니다")


def _target(data, mode):
    truth = data["y"]
    return truth - data["X"]["ratio_pct"] if mode == "delta" else truth


def _cohort_digest(rows):
    digest = hashlib.sha256()
    columns = [*KEY, LABEL]
    for stack, item, clock, label in rows.sort_values(KEY)[columns].itertuples(index=False, name=None):
        line = json.dumps([stack, item, clock.isoformat(), float(label)], ensure_ascii=False, allow_nan=False)
        digest.update((line + "\n").encode("utf-8"))
    return digest.hexdigest()


def run(model_id, output_dir, input_path=None):
    if model_id not in MODEL_IDS:
        raise ValueError("미지원 모델 ID")
    if version("lightgbm") != LIGHTGBM_VERSION:
        raise RuntimeError(f"LightGBM {LIGHTGBM_VERSION} 환경 필요")
    from lightgbm import LGBMRegressor, early_stopping
    pollutant, source, mode = MODELS[model_id]
    datasets, metadata, baseline = _data(model_id, input_path)
    for split, data in datasets.items():
        _validate_split(split, data, pollutant)
    del data

    train = datasets.pop("train")
    validation = datasets["validation"]
    model = LGBMRegressor(**MODEL_SETTINGS)
    model.fit(
        train["X"], _target(train, mode),
        eval_set=[(validation["X"], _target(validation, mode))], eval_metric="rmse",
        callbacks=[early_stopping(stopping_rounds=STOPPING_ROUNDS, first_metric_only=True)],
    )
    best_iteration = int(model.best_iteration_)
    if best_iteration <= 0:
        raise ValueError("Validation 최적 iteration이 없습니다")
    metrics = {"train": {"rows": len(train["y"])}}
    del train, validation

    predictions, signatures = [], {}
    for split in ("validation", "test"):
        data = datasets.pop(split)
        current = data["X"]["ratio_pct"].to_numpy(dtype=float)
        prediction = np.asarray(model.predict(data["X"], num_iteration=best_iteration), dtype=float)
        if mode == "delta":
            prediction = prediction + current
        metrics[split] = evaluate(data["y"], prediction, current)

        rows = data["rows"].copy()
        rows["split"] = split
        rows["ratio_pct"] = current
        rows[LABEL] = data["y"].to_numpy(dtype=float)
        rows["pred_ratio_60m"] = prediction
        signatures[split] = _cohort_digest(rows)
        predictions.append(rows)
        del rows, data

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:12]
    metadata.update(
        issue=111, model_id=model_id, algorithm="lightgbm", model_class=type(model).__name__,
        lightgbm_version=LIGHTGBM_VERSION, sklearn_version=version("scikit-learn"),
        feature_columns=list(FEATURE_COLUMNS), pollutant=pollutant, training_source=source,
        baseline_reference=baseline, training_mode=mode, label_column=LABEL,
        training_target=LABEL if mode == "direct" else f"{LABEL} - ratio_pct",
        prediction_transform={"type": "identity"} if mode == "direct" else
                             {"type": "add_feature", "feature": "ratio_pct"},
        output_contract={"field": "pred_ratio_60m", "horizon_minutes": 60,
                         "unit": "percent_of_standard", "clipping": False},
        model_settings=model.get_params(deep=False), best_iteration=best_iteration,
        early_stopping={"split": "validation", "metric": "rmse", "rounds": STOPPING_ROUNDS},
        evaluation_cohort_sha256=signatures, run_id=run_id,
    )
    return save_artifacts(model, model_id, metrics, metadata, Path(output_dir) / run_id,
                          evaluation_predictions=pd.concat(predictions, ignore_index=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR"))
    parser.add_argument("--input", default=os.environ.get("SM_CHANNEL_TRAIN"))
    args = parser.parse_args()
    if not args.output_dir:
        parser.error("--output-dir 또는 SM_MODEL_DIR가 필요합니다")
    return run(args.model_id, args.output_dir, args.input)

