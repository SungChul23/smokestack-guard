"""V4 국내 실측 평가: Validation 임계값 고정, 변화량 회귀는 복원된 농도로만 평가."""
import numpy as np
import pandas as pd
from .config import PERIODS
from ..common import evaluation as legacy_evaluation


def validation_points(y, probability):
    main = legacy_evaluation.select_f2_threshold(y, probability)
    y, p = legacy_evaluation._validate_pair(y, probability, classification=True)
    values, inverse, counts = np.unique(p, return_inverse=True, return_counts=True)
    positive = np.bincount(inverse[y == 1], minlength=len(values))
    tp = positive[::-1].cumsum()[::-1]
    fp = counts[::-1].cumsum()[::-1] - tp
    negatives = int((y == 0).sum())
    eligible = np.flatnonzero(fp / negatives <= .01)
    if len(eligible):
        chosen = max(eligible, key=lambda i: (tp[i], tp[i]/(tp[i]+fp[i]), values[i]))
        low_fp = float(values[chosen])
    else:
        low_fp = None  # FPR 제약을 만족하는 비어 있지 않은 경보 집합 없음.
    return {"f2": main["threshold"], "fpr_1pct": low_fp, "selection_split": "ktms_validation"}


def event_and_alarm_metrics(data, y, alerted, split):
    keys = data["keys"]
    events = data["event_keys"]
    positives = keys[y == 1]
    warnings = keys[alerted & (y == 1)]
    eligible_60 = np.isin(events - 2, positives)
    eligible_30 = np.isin(events - 1, positives)
    warn_60 = np.isin(events - 2, warnings)
    warn_30 = np.isin(events - 1, warnings)
    eligible = int((eligible_60 | eligible_30).sum())
    detected = int((warn_60 | warn_30).sum())
    first_60 = int(warn_60.sum())

    # 한 굴뚝·물질의 연속 30분 경보를 한 묶음으로 센다.
    alert_order = np.argsort(keys[alerted])
    alert_keys = keys[alerted][alert_order]
    if len(alert_keys):
        starts = np.r_[0, np.flatnonzero(np.diff(alert_keys) != 1) + 1]
        false_episodes = int((np.maximum.reduceat(y[alerted][alert_order], starts) == 0).sum())
    else:
        false_episodes = 0
    start, end = PERIODS[split]
    days = (pd.Timestamp(end) - pd.Timestamp(start)).total_seconds() / 86400
    return {
        "observed_events": len(events),
        "eligible_events": eligible,
        "detected_events": detected,
        "event_recall": detected / eligible if eligible else None,
        "first_warning_60m": first_60,
        "first_warning_30m": detected - first_60,
        "false_alarm_episodes": false_episodes,
        "false_alarm_episodes_per_day": false_episodes / days,
        "alarm_day_denominator": days,
    }


def classification_metrics(data, probability, points, split):
    y = data["y"].to_numpy(float)
    probability = np.asarray(probability)
    result = legacy_evaluation.evaluate_classifier(y, probability, points["f2"])
    low_fp = (legacy_evaluation.evaluate_classifier(y, probability, points["fpr_1pct"])
              if points["fpr_1pct"] is not None else
              {"recall": 0.0 if (y == 1).any() else None, "fp": 0, "tn": int((y == 0).sum())})
    result.update(rows=len(y), positive=int((y == 1).sum()),
                  recall_at_fpr_1pct=low_fp["recall"],
                  fpr_1pct_point={"threshold": points["fpr_1pct"], "selection_split": "ktms_validation",
                                  "actual_fpr": low_fp["fp"]/(low_fp["fp"]+low_fp["tn"]) if low_fp["fp"]+low_fp["tn"] else None,
                                  "note": "Test FPR may differ from 1%"},
                  evaluation_weighted=False)
    result["events_and_alarms"] = event_and_alarm_metrics(data, y, probability >= points["f2"], split)
    result["history_cohorts"] = {}
    for cohort in ("complete", "partial"):
        mask = data["rows"].history_cohort.eq(cohort).to_numpy()
        result["history_cohorts"][cohort] = ({"rows": int(mask.sum()), **legacy_evaluation.evaluate_classifier(y[mask], probability[mask], points["f2"])}
                                                   if mask.any() else {"rows": 0, "metrics": None})
    return result


def regression_metrics(data, restored):
    truth = data["y"].to_numpy(float)
    current = data["X"]["ratio_pct"].to_numpy(float)
    result = legacy_evaluation.evaluate_regressor(truth, restored)
    baseline = legacy_evaluation.evaluate_regressor(truth, current)
    result.update(rows=len(truth), persistence=baseline,
                  mae_improvement_pct=100*(1-result["mae"]/baseline["mae"]) if baseline["mae"] else None,
                  rmse_improvement_pct=100*(1-result["rmse"]/baseline["rmse"]) if baseline["rmse"] else None,
                  evaluation_scale="restored future ratio_pct; no clipping")
    result["by_current_ratio"] = {}
    for name, mask in (("below50", current < 50), ("50to80", (current >= 50)&(current < 80)),
                       ("80to90", (current >= 80)&(current < 90)), ("90plus", current >= 90),
                       ("future90plus", truth >= 90)):
        if not mask.any():
            result["by_current_ratio"][name] = {"rows": 0, "metrics": None}
            continue
        error = restored[mask]-truth[mask]
        result["by_current_ratio"][name] = {"rows": int(mask.sum()),
            **legacy_evaluation.evaluate_regressor(truth[mask], restored[mask]),
            "underprediction_rate": float((error < 0).mean()),
            "mean_underprediction_pp": float(np.maximum(-error, 0).mean()),
            "mean_signed_error_pp": float(error.mean())}
    return result
