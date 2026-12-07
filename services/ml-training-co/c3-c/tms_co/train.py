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


ALGORITHM = "xgboost"


def fit_model(train, validation):
    # 기존 v2 XGBClassifier의 random_state와 scale_pos_weight 설정을 이어받는다.
    from xgboost import XGBClassifier, __version__

    model=XGBClassifier(random_state=42,scale_pos_weight=5,n_estimators=100,n_jobs=4)
    model.fit(train["X"],train["y"])
    total=model.get_booster().num_boosted_rounds()
    if total!=100:
        raise ValueError("전체 XGBoost 트리 수 불일치")
    y=validation["y"].to_numpy()
    pos=list(model.classes_).index(1)
    ap=[float(average_precision_score(y,model.predict_proba(validation["X"],iteration_range=(0,n))[:,pos]))
        for n in range(1,total+1)]
    best=max(range(len(ap)),key=ap.__getitem__)
    chosen=model.get_booster()[:best+1]
    chosen.set_attr(scikit_learn=json.dumps({"_estimator_type":"classifier"}))
    model.load_model(chosen.save_raw(raw_format="ubj"))
    model.set_params(n_estimators=best+1)
    if model.get_booster().num_boosted_rounds()!=best+1 or tuple(model.feature_names_in_)!=FEATURE_COLUMNS:
        raise ValueError("저장 XGBoost 트리 또는 Feature 순서 오류")
    return model, {"split":"validation","metric":"average_precision","value":ap[best],"tree_count":best+1,
                   "trained_tree_count":total,"library_version":__version__}, {"scale_pos_weight":5}, (
        lambda m,x: m.predict_proba(x)[:,pos]
    )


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

