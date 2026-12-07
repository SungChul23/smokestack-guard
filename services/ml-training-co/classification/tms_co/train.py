"""C1-C 및 C2-C의 Validation AP 기반 CatBoost 학습."""
import argparse
from importlib.metadata import version
import os
from pathlib import Path
from uuid import uuid4

from .artifacts import save_artifacts
from .config import CATBOOST_VERSION, FEATURE_COLUMNS, MODELS
from .dataset import ENTRY, prepare
from .evaluation import evaluate, select_f2_threshold

MODEL_SETTINGS = dict(loss_function="Logloss", iterations=300, learning_rate=.05, depth=6,
                      grow_policy="SymmetricTree", l2_leaf_reg=3.0, boosting_type="Plain",
                      nan_mode="Min", scale_pos_weight=5, random_seed=42, thread_count=4,
                      eval_metric="PRAUC:type=Classic;use_weights=False", task_type="CPU",
                      use_best_model=False, allow_writing_files=False)


def _select_tree_count(model, validation, positive):
    from sklearn.metrics import average_precision_score

    y = validation["y"].to_numpy()
    scores = [float(average_precision_score(y, p[:, positive]))
              for p in model.staged_predict_proba(validation["X"], eval_period=1, thread_count=4)]
    if len(scores) != MODEL_SETTINGS["iterations"] or model.tree_count_ != len(scores):
        raise ValueError("전체 학습 트리 수와 Validation AP 평가 수가 다릅니다")
    best = max(range(len(scores)), key=scores.__getitem__)
    return best + 1, scores[best]


def run(model_id, output_dir):
    from catboost import CatBoostClassifier

    if version("catboost") != CATBOOST_VERSION:
        raise RuntimeError(f"CatBoost {CATBOOST_VERSION} 환경이 필요합니다")
    history = MODELS[model_id]
    datasets, metadata = prepare(model_id)
    train = datasets.pop("train")
    validation = datasets["validation"]
    for name, data in (("train", train), ("validation", validation)):
        if data["y"].nunique() != 2:
            raise ValueError(f"{name}: CO 분류의 두 클래스가 필요합니다")
    model = CatBoostClassifier(**MODEL_SETTINGS)
    model.fit(train["X"], train["y"], eval_set=(validation["X"], validation["y"]))
    positive = list(model.classes_).index(1)
    tree_count, best_ap = _select_tree_count(model, validation, positive)
    if tree_count < model.tree_count_:
        model.shrink(ntree_end=tree_count)
    if model.tree_count_ != tree_count or tuple(model.feature_names_) != FEATURE_COLUMNS:
        raise ValueError("CO 분류 저장 트리 또는 Feature 순서 불일치")
    threshold = select_f2_threshold(
        validation["y"], model.predict_proba(validation["X"], thread_count=4)[:, positive]
    )["threshold"]
    metrics = {"train": {"rows": len(train["y"]), "positive": int(train["y"].eq(1).sum())}}
    del train

    for split, data in datasets.items():
        probabilities = model.predict_proba(data["X"], thread_count=4)[:, positive]
        metrics[split] = evaluate(data, probabilities, threshold, split, metadata["audit"][split])
    metadata.update(
        issue=115, model_id=model_id, algorithm="catboost", catboost_version=CATBOOST_VERSION,
        model_class=type(model).__name__, task="classification", pollutant="co", training_source="ktms",
        feature_columns=list(FEATURE_COLUMNS), label_column=ENTRY, training_target=ENTRY,
        model_settings=model.get_params(), tree_count=tree_count, best_iteration=tree_count - 1,
        tree_selection={"split": "validation", "metric": "average_precision", "value": best_ap,
                        "trained_tree_count": MODEL_SETTINGS["iterations"], "tie_break": "fewest_trees"},
        classification_threshold=threshold,
        validation_points={"f2": threshold, "selection_split": "ktms_validation"},
        inference_contract={"history": history, "missing": "NaN" if history == "partial" else "none",
                            "requires_future_observations": False,
                            "serving_adapter_review_required": True},
    )
    return save_artifacts(model, model_id, metrics, metadata, Path(output_dir) / uuid4().hex[:12])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR"))
    args = parser.parse_args()
    if not args.output_dir:
        parser.error("--output-dir 또는 SM_MODEL_DIR가 필요합니다")
    return run(args.model_id, args.output_dir)

