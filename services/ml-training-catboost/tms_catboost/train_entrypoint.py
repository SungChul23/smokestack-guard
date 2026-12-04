"""V5.1 CatBoost 학습 진입점."""
import argparse
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
from uuid import uuid4

from .artifacts import MODEL_IDS, save_artifacts
from .config import CATBOOST_VERSION, EARLY_STOPPING_METRIC, FEATURE_COLUMNS, MODELS, MODEL_VERSION, STOPPING_ROUNDS
from .dataset import prepare
from .evaluation import evaluate_split, signature
from .common.monitoring import _log_memory as log_memory


def _select_tree_count(model, validation, positive):
    from sklearn.metrics import average_precision_score

    curve = []
    y = validation["y"].to_numpy()
    for count, probability in enumerate(
        model.staged_predict_proba(validation["X"], eval_period=1, thread_count=4), start=1
    ):
        curve.append((count, float(average_precision_score(y, probability[:, positive]))))
    if len(curve) != model.tree_count_:
        raise ValueError("Validation AP가 전체 트리 수와 일치하지 않습니다")
    # staged 예측은 트리 수 오름차순이며 max는 동점인 첫 항목을 반환한다.
    selected, _ = max(curve, key=lambda pair: pair[1])
    return selected, curve


def run(model_id, output_dir, *, batch_size=65536, input_path=None,
        normalized_silver_confirmed=False):
    if model_id not in MODELS or model_id not in MODEL_IDS:
        raise ValueError("모델 등록/저장 허용 목록 불일치")
    try:
        installed = version("catboost")
        from catboost import CatBoostClassifier
    except (PackageNotFoundError, ImportError, OSError, ValueError) as exc:
        raise RuntimeError(
            f"CatBoost {CATBOOST_VERSION} import 실패. 컨테이너 requirements 설치 로그를 확인하세요."
        ) from exc
    if installed != CATBOOST_VERSION:
        raise RuntimeError(f"CatBoost {CATBOOST_VERSION} 환경 필요. 설치 버전: {installed}")
    import pandas as pd

    cfg = MODELS[model_id]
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
    select_by_ap = cfg.get("select_by_validation_ap", False)
    stopping = ({"use_best_model": False} if select_by_ap else
                {"early_stopping_rounds": STOPPING_ROUNDS, "use_best_model": True})
    model = CatBoostClassifier(
        loss_function="Logloss", iterations=300, learning_rate=0.05, depth=6,
        grow_policy="SymmetricTree", l2_leaf_reg=3.0, boosting_type="Plain",
        nan_mode="Min", scale_pos_weight=cfg["scale_pos_weight"], random_seed=42,
        thread_count=4, eval_metric=EARLY_STOPPING_METRIC, task_type="CPU", **stopping,
    )
    log_memory(f"{model_id}/fit_before", include_cgroup=True)
    model.fit(train["X"], train["y"], eval_set=(validation["X"], validation["y"]))
    log_memory(f"{model_id}/fit_after", include_cgroup=True)
    best_iteration = int(model.get_best_iteration())
    positive = list(model.classes_).index(1)
    selection = {}
    curve = None
    if select_by_ap:
        trained_tree_count = int(model.tree_count_)
        if trained_tree_count != 300:
            raise ValueError(f"N5.2-C 전체 학습 트리 수가 300개와 다릅니다: {trained_tree_count}")
        selected, curve = _select_tree_count(model, validation, positive)
        selection = {
            "trained_tree_count": trained_tree_count,
            "catboost_prauc_best_iteration": best_iteration,
            "tree_selection": {"split": "validation", "metric": "sklearn.average_precision_score",
                               "tie_break": "fewest_trees", "selected_tree_count": selected,
                               "validation_ap": curve[selected - 1][1]},
        }
        model.shrink(ntree_end=selected)
        if model.tree_count_ != selected:
            raise ValueError("선정 트리 수와 shrink 후 모델 트리 수가 다릅니다")
        best_iteration = selected - 1
    tree_count = int(model.tree_count_)
    if not 0 <= best_iteration < tree_count or tuple(model.feature_names_) != FEATURE_COLUMNS:
        raise ValueError("CatBoost 최적 iteration 또는 Feature 순서 계약 불일치")
    metrics = {"train": {"rows": len(train["y"]), "positive": int(train["y"].eq(1).sum())}}
    del validation, train

    predictions, signatures = [], {}
    points = None
    for name in ("validation", "test"):
        data = datasets.pop(name)
        log_memory(f"{model_id}/{name}_before", include_cgroup=True)
        probability = model.predict_proba(data["X"], ntree_end=tree_count, thread_count=4)[:, positive]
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
        model_id=model_id, version_family="V5", model_version=cfg.get("model_version", MODEL_VERSION), issue=103,
        candidate="catboost-algorithm-comparison", baseline_reference=cfg["baseline"],
        algorithm="catboost", catboost_version=CATBOOST_VERSION, sklearn_version=version("scikit-learn"),
        model_class=type(model).__name__, task="classification", pollutant=cfg["pollutant"],
        feature_columns=list(FEATURE_COLUMNS), training_source=cfg["source"], synthetic_used=False,
        feature_version="v1", label_version="v1", quality_policy_version="v2",
        model_settings=model.get_params(), effective_model_settings=model.get_all_params(),
        best_iteration=best_iteration, best_iteration_index_base=0, tree_count=tree_count,
        early_stopping=(None if select_by_ap else
                        {"split": "validation", "metric": EARLY_STOPPING_METRIC, "rounds": STOPPING_ROUNDS}),
        reported_ap="sklearn.metrics.average_precision_score",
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
        **selection,
    )
    log_memory(f"{model_id}/save_before", include_cgroup=True)
    return save_artifacts(model, model_id, metrics, metadata, parent,
                          evaluation_predictions=pd.concat(predictions, ignore_index=True),
                          validation_ap_curve=curve)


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

