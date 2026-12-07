"""대만/국내 V6 코호트 기반 CPU TCN 학습 및 평가."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import numpy as np
import torch

from .artifacts import save
from .config import ARCHITECTURE, FEATURE_COLUMNS, MODELS, SEQUENCE_COLUMNS, TRAINING
from .data import check_cohort, load_data
from .evaluation import evaluate
from .network import build_model

LABEL = "label_ratio_60m"
SEQUENCE_INDICES = [FEATURE_COLUMNS.index(col) for col in SEQUENCE_COLUMNS]
RATIO_INDEX = FEATURE_COLUMNS.index("ratio_pct")


def _pack(datasets):
    for split in ("train", "validation", "test"):
        data = datasets.pop(split)
        x = data["X"]
        features = np.empty((len(x), len(FEATURE_COLUMNS)), dtype=np.float32)
        for i, column in enumerate(FEATURE_COLUMNS):
            features[:, i] = x[column].to_numpy(dtype=np.float32)
        if not np.isfinite(features).all():
            raise ValueError(f"{split}: float32 Feature 범위를 벗어났습니다")
        yield features, x["ratio_pct"].to_numpy(dtype=np.float64, copy=True), data["y"].to_numpy(dtype=np.float64, copy=True)
        del data, x


def _normalization(train):
    x = train[0]
    mean = x.mean(axis=0, dtype=np.float64)
    squared = np.zeros_like(mean)
    batch = TRAINING["batch_size"]
    for start in range(0, len(x), batch):
        centered = x[start:start + batch] - mean
        squared += np.square(centered).sum(axis=0)
    scale = np.sqrt(squared / len(x))
    return mean, np.where(scale == 0, 1, scale)


def _inputs(features, mean, scale):
    normalized = ((features - mean) / scale).astype(np.float32)
    # 시계열은 각 슬롯과 동일한 22열 Train 정규화 통계를 공유한다.
    return torch.from_numpy(normalized[:, SEQUENCE_INDICES].copy()), torch.from_numpy(normalized)


@torch.inference_mode()
def _predict(model, data, mean, scale, mode):
    x, current, _ = data
    model.eval()
    result = np.empty(len(x), dtype=np.float64)
    batch = TRAINING["batch_size"]
    for start in range(0, len(x), batch):
        stop = start + batch
        result[start:stop] = model(*_inputs(x[start:stop], mean, scale)).numpy()
    if mode == "delta":
        result += current
    if not np.isfinite(result).all():
        raise ValueError("복원된 예측값에 NaN 또는 Inf가 있습니다")
    return result


def _fit(model, train, validation, mean, scale, mode):
    settings = TRAINING
    optimizer = torch.optim.AdamW(model.parameters(), lr=settings["learning_rate"],
                                  weight_decay=settings["weight_decay"])
    loss_fn = torch.nn.MSELoss()
    rng = np.random.default_rng(settings["seed"])
    x, current, truth = train
    target = ((truth - current) if mode == "delta" else truth).astype(np.float32)
    if not np.isfinite(target).all():
        raise ValueError("float32 Target 범위를 벗어났습니다")
    batch = settings["batch_size"]
    best_epoch, best_rmse = 0, float("inf")
    best_weights = None
    for epoch in range(1, settings["max_epochs"] + 1):
        model.train()
        order = rng.permutation(len(x))
        for start in range(0, len(order), batch):
            rows = order[start:start + batch]
            optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(model(*_inputs(x[rows], mean, scale)), torch.from_numpy(target[rows]))
            loss.backward()
            optimizer.step()
        predicted = _predict(model, validation, mean, scale, mode)
        rmse = float(np.sqrt(np.square(predicted - validation[2]).mean()))
        print(f"epoch={epoch} validation_rmse={rmse:.8g}", flush=True)
        if not np.isfinite(rmse):
            raise ValueError("Validation RMSE가 비유한 값입니다")
        if rmse < best_rmse:
            best_epoch, best_rmse = epoch, rmse
            best_weights = deepcopy(model.state_dict())
        print(f"epoch={epoch} validation_rmse={rmse:.6f} best_epoch={best_epoch}", flush=True)
        if epoch - best_epoch >= settings["patience"]:
            break
    model.load_state_dict(best_weights)
    return {"best_epoch": best_epoch, "epochs_trained": epoch, "best_validation_rmse": best_rmse,
            "selection_split": "validation", "selection_metric": "rmse"}


def run(model_id, output_dir, input_path=None):
    pollutant, source, mode = MODELS[model_id]
    torch.set_num_threads(TRAINING["cpu_threads"])
    torch.set_num_interop_threads(1)
    torch.manual_seed(TRAINING["seed"])
    datasets, metadata = load_data(model_id, input_path)
    signatures = check_cohort(datasets, metadata, source, pollutant)
    train, validation, test = _pack(datasets)
    mean, scale = _normalization(train)
    model = build_model()
    started = perf_counter()
    training = _fit(model, train, validation, mean, scale, mode)
    training["training_seconds"] = perf_counter() - started
    metrics = {"train": {"rows": len(train[2])}, **training}
    del train
    for split, data in (("validation", validation), ("test", test)):
        prediction = _predict(model, data, mean, scale, mode)
        metrics[split] = evaluate(data[2], prediction, data[1])

    metadata.update(
        issue=111, model_id=model_id, algorithm="tcn", model_class=type(model).__name__,
        pytorch_version=str(torch.__version__), pollutant=pollutant, training_source=source,
        feature_columns=list(FEATURE_COLUMNS), sequence_columns=list(SEQUENCE_COLUMNS),
        sequence_input={"shape": ["batch", 6], "internal_shape": ["batch", 1, 6], "interval_minutes": 30},
        architecture=ARCHITECTURE, training_settings=TRAINING, training_mode=mode,
        checkpoint_format="pytorch_state_dict", label_column=LABEL,
        training_target=LABEL if mode == "direct" else f"{LABEL} - ratio_pct",
        normalization={"fit_split": "train", "mean": mean.tolist(), "scale": scale.tolist(),
                       "sequence_statistics": "reuse_by_feature_name", "scale_convention": "population_std_or_one",
                       "target": "identity", "feature_dtype": "float32"},
        prediction_transform=({"type": "identity"} if mode == "direct" else
                              {"type": "add_feature", "feature": FEATURE_COLUMNS[RATIO_INDEX]}),
        output_contract={"field": "pred_ratio_60m", "unit": "percent_of_standard",
                         "horizon_minutes": 60, "clipping": False},
        baseline_cohort_verification={"train": "row_count_only", "validation": "key_label_and_ratio_sha256",
                                      "test": "key_label_and_ratio_sha256"},
        evaluation_cohort_sha256=signatures,
    )
    run_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid4().hex[:12]}"
    return save(model, metadata, metrics, Path(output_dir) / model_id / run_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR"))
    parser.add_argument("--input", default=os.environ.get("SM_CHANNEL_TRAIN"))
    args = parser.parse_args()
    if not args.output_dir:
        parser.error("--output-dir 또는 SM_MODEL_DIR가 필요합니다")
    return run(args.model_id, args.output_dir, args.input)

