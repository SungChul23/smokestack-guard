"""Issue #115 추가 CO 분류 실험."""
import argparse
import json
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score

from .artifacts import save_artifacts
from .config import FEATURE_COLUMNS, MODELS
from .dataset import ENTRY, prepare
from .evaluation import evaluate

CAPS = (.005, .01, .02, .03)


ALGORITHM = "catboost"


def fit_model(train, validation):
    from catboost import CatBoostClassifier, __version__

    weights, groups = train_weights(train)
    params = dict(loss_function="Logloss", iterations=300, learning_rate=.05, depth=6,
                  grow_policy="SymmetricTree", l2_leaf_reg=3., boosting_type="Plain",
                  nan_mode="Min", random_seed=42, thread_count=4,
                  eval_metric="PRAUC:type=Classic;use_weights=False", task_type="CPU",
                  use_best_model=False, allow_writing_files=False)
    model = CatBoostClassifier(**params)
    forbidden = {"scale_pos_weight", "class_weights", "auto_class_weights"}
    if forbidden.intersection(model.get_params()):
        raise ValueError("sample_weight에 클래스 가중치를 중첩할 수 없습니다")
    model.fit(train["X"], train["y"], sample_weight=weights,
              eval_set=(validation["X"], validation["y"]), verbose=False)
    if model.get_all_params().get("class_weights") not in (None, [], [1, 1]):
        raise ValueError("CatBoost 학습 후 클래스 가중치 중첩 확인")
    positive = list(model.classes_).index(1)
    y = validation["y"].to_numpy()
    ap = [float(average_precision_score(y,p[:,positive]))
          for p in model.staged_predict_proba(validation["X"],eval_period=1,thread_count=4)]
    if len(ap)!=params["iterations"] or model.tree_count_!=len(ap):
        raise ValueError("Validation AP 트리 결과 불일치")
    best=max(range(len(ap)),key=ap.__getitem__)
    if best+1<len(ap):
        model.shrink(ntree_end=best+1)
    if model.tree_count_!=best+1 or tuple(model.feature_names_)!=FEATURE_COLUMNS:
        raise ValueError("저장 모델의 트리 또는 Feature 순서 오류")
    return model, {"split":"validation","metric":"average_precision","value":ap[best],"tree_count":best+1,
                   "trained_tree_count":len(ap),"library_version":__version__}, groups, (
        lambda m,x: m.predict_proba(x,thread_count=4)[:,positive]
    )


def train_weights(train):
    y = train["y"].to_numpy()
    slots = ["ratio_pct", *[f"ratio_lag_{30*j}m" for j in range(1, 6)]]
    history = train["X"][slots].to_numpy()
    complete = train["rows"].history_cohort.eq("complete").to_numpy()
    positive = y == 1
    special = positive & complete & np.isfinite(history).all(axis=1) & (history < 50).all(axis=1)
    weights = np.where(special, 10, np.where(positive, 5, 1))
    groups = {"negative": ~positive, "positive_regular": positive & ~special, "positive_low_six_slots": special}
    audit = {name: {"rows": int(mask.sum()), "weight_sum": int(weights[mask].sum()),
                    "weight": {"negative": 1, "positive_regular": 5, "positive_low_six_slots": 10}[name],
                    "complete_rows": int((mask & complete).sum()), "partial_rows": int((mask & ~complete).sum())}
             for name, mask in groups.items()}
    return weights, audit


def threshold_at_fpr(y, p, cap):
    values, inverse, counts = np.unique(p, return_inverse=True, return_counts=True)
    tp = np.bincount(inverse[y == 1], minlength=len(values))[::-1].cumsum()[::-1]
    fp = counts[::-1].cumsum()[::-1] - tp
    limit = int(np.floor((y == 0).sum() * cap + 1e-9))
    eligible = np.flatnonzero((fp <= limit) & (tp > 0))
    if not len(eligible):
        if np.any(p >= 1):
            raise ValueError("경보 없음 임계값을 표현할 수 없습니다")
        return 1.0
    return float(values[max(eligible, key=lambda j: (tp[j], -fp[j], values[j]))])


def run(model_id, output_dir, input_path):
    datasets, metadata = prepare(model_id, input_path)
    train = datasets.pop("train")
    validation = datasets["validation"]
    for name, data in (("train", train), ("validation", validation)):
        if data["y"].nunique() != 2:
            raise ValueError(f"{name}: CO 분류에 두 클래스가 필요합니다")
    print(f"{model_id}: fit 시작, train={len(train['y']):,}", flush=True)
    model, selection, weight_info, predict = fit_model(train, validation)
    scores = {name: predict(model, data["X"]) for name, data in datasets.items()}
    metrics = {"train": {"rows": len(train["y"]), "positive": int(train["y"].eq(1).sum()),
                         "weights": weight_info}, "evaluation_role": {"test": "exploratory_previously_seen"}}
    # FPR은 모델 전체 적격 Validation 집단에서 결정한다.
    points = {str(cap): threshold_at_fpr(validation["y"].to_numpy(), scores["validation"], cap) for cap in CAPS}
    metrics["validation_fpr_caps"] = {
        key: {name: evaluate(data, scores[name], threshold, name, metadata["audit"][name])
              for name, data in datasets.items()} for key, threshold in points.items()
    }
    metadata.update(issue=115, model_id=model_id, version_family="V7", algorithm=ALGORITHM,
                    model_class=type(model).__name__, task="classification", pollutant="co", training_source="ktms",
                    feature_columns=list(FEATURE_COLUMNS), label_column=ENTRY, training_target=ENTRY,
                    model_settings=model.get_params(), tree_selection=selection,
                    validation_points={"fpr_caps": points, "selection_split": "ktms_validation"},
                    classification_threshold=points["0.01"], weights=weight_info, test_role="exploratory_previously_seen",
                    inference_contract={"history": MODELS[model_id], "missing": "NaN only for verified partial history",
                                        "offline_partial_flag_is_not_serving_evidence": True,
                                        "requires_future_observations": False},
                    serving_adapter={"needs": ["co item routing", "validated partial-history NaN input", "stored FPR threshold"]})
    if ALGORITHM=="xgboost":
        metadata["model_settings"]["missing"]="NaN"
        metadata["serving_adapter"]["needs"].append("XGBClassifier selected iteration")
    metadata["library_version"]=selection["library_version"]
    return save_artifacts(model, model_id, metrics, metadata, Path(output_dir))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id",required=True,choices=tuple(MODELS))
    parser.add_argument("--output-dir",required=True)
    parser.add_argument("--input-file",required=True)
    args=parser.parse_args()
    return run(args.model_id,args.output_dir,args.input_file)

