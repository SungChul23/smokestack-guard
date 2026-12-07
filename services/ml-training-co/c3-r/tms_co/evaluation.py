"""회귀 평가는 복원된 60분 후 비율로 수행한다."""
import numpy as np
from sklearn.metrics import r2_score

from .config import SURGE_DELTA_PP


def _metrics(truth, prediction, current):
    rows = len(truth)
    result = {"rows": rows, "mae": None, "rmse": None, "r2": None,
              "underprediction_rate": None, "mean_bias_pp": None,
              "persistence": None, "persistence_improvement_pct": None}
    if not rows:
        return result

    error = prediction - truth
    baseline = current - truth
    mae = float(np.abs(error).mean())
    rmse = float(np.sqrt(np.square(error).mean()))
    p_mae = float(np.abs(baseline).mean())
    p_rmse = float(np.sqrt(np.square(baseline).mean()))
    r2_defined = rows > 1 and not np.all(truth == truth[0])
    result.update(
        mae=mae, rmse=rmse, r2=float(r2_score(truth, prediction)) if r2_defined else None,
        underprediction_rate=float((error < 0).mean()), mean_bias_pp=float(error.mean()),
        persistence={"mae": p_mae, "rmse": p_rmse,
                     "r2": float(r2_score(truth, current)) if r2_defined else None},
        persistence_improvement_pct={
            "mae": 100 * (1 - mae / p_mae) if p_mae else None,
            "rmse": 100 * (1 - rmse / p_rmse) if p_rmse else None,
        },
    )
    return result


def evaluate(truth, prediction, current):
    truth, prediction, current = (np.asarray(x, dtype=float) for x in (truth, prediction, current))
    if (truth.ndim != 1 or prediction.shape != truth.shape or current.shape != truth.shape
            or not len(truth) or not all(np.isfinite(x).all() for x in (truth, prediction, current))):
        raise ValueError("회귀 평가 배열 크기 또는 유한값 계약 불일치")
    result = _metrics(truth, prediction, current)
    cohorts = {
        "actual_below_90": truth < 90,
        "actual_90_to_100": (truth >= 90) & (truth < 100),
        "actual_ge_90": truth >= 90,
        "actual_ge_100": truth >= 100,
        "actual_ge_200": truth >= 200,
        "actual_ge_1000": truth >= 1000,
        "surge_60m": truth - current >= SURGE_DELTA_PP,
        "rapid_fall_60m": truth - current <= -SURGE_DELTA_PP,
        "stable_60m": np.abs(truth-current) < SURGE_DELTA_PP,
        "new_risk_entry": (current < 90) & (truth >= 90),
    }
    result["by_actual_cohort"] = {
        key: _metrics(truth[mask], prediction[mask], current[mask]) for key, mask in cohorts.items()
    }
    for name in ("actual_ge_90", "actual_ge_100", "actual_ge_200", "actual_ge_1000", "new_risk_entry"):
        mask = cohorts[name]
        stats = result["by_actual_cohort"][name]
        misses = int((mask & (prediction < 90)).sum())
        stats.update(predicted_below_90=misses,
                     predicted_below_90_rate=misses / stats["rows"] if stats["rows"] else None)
    sse = float(np.square(prediction-truth).sum())
    order = np.sort(np.square(prediction-truth))[::-1]
    result["extreme_error_contribution"] = {
        str(fraction): {"rows": int(np.ceil(len(order)*fraction)),
                        "sse_share": float(order[:int(np.ceil(len(order)*fraction))].sum()/sse) if sse else None}
        for fraction in (.01, .001)
    }
    for cohort, mask in cohorts.items():
        stats = result["by_actual_cohort"][cohort]
        stats["sse_share"] = float(np.square(prediction[mask]-truth[mask]).sum()/sse) if sse else None
    result["surge_definition"] = {"minimum_delta_pp": SURGE_DELTA_PP, "period_minutes": 60}
    return result

