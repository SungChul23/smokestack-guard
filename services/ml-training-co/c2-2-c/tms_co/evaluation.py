"""공통 완전 이력, 부분 이력 및 전체 모집단의 CO 분류 평가."""
import numpy as np
import pandas as pd

from .config import PERIODS
from .dataset import signature
from .row_metrics import evaluate_classifier, select_f2_threshold


def _rate(count, denominator):
    return count / denominator if denominator else None


def _rows(y, probability, threshold):
    if not len(y):
        return {"rows": 0, "positive": 0, "metrics": None}
    result = evaluate_classifier(y, probability, threshold)
    result.update(rows=len(y), positive=int((y == 1).sum()),
                  fpr=_rate(result["fp"], result["fp"] + result["tn"]))
    return result


def _events(catalog, positive_keys, warned_keys):
    events = catalog["events"]
    available = np.isin(events - 2, positive_keys) | np.isin(events - 1, positive_keys)
    warned_60 = np.isin(events - 2, warned_keys)
    warned_30 = ~warned_60 & np.isin(events - 1, warned_keys)
    groups = {
        "all": np.ones(len(events), dtype=bool),
        "first_observed_by_stack_in_split": catalog["first_observed_by_stack"],
        "no_exceedance_in_six_slots_at_t_minus_60": catalog["recent_no_exceedance"],
        "low_ratio_six_slots": catalog["low_six_slots"],
        "recent_exceedance": catalog["recent_exceedance"],
        "history_incomplete": catalog["history_incomplete"],
    }
    result = {}
    for name, group in groups.items():
        observed = int(group.sum())
        eligible = int((available & group).sum())
        first_60 = int((warned_60 & group).sum())
        first_30 = int((warned_30 & group).sum())
        detected = first_60 + first_30
        result[name] = {
            "observed_events": observed, "eligible_events": eligible, "detected_events": detected,
            "event_recall": _rate(detected, eligible),
            "population_event_recall": _rate(detected, observed),
            "event_coverage": _rate(eligible, observed),
            "first_warning_60m": first_60, "first_warning_30m": first_30,
            "warning_60m_rate": _rate(first_60, observed),
        }
    return result


def evaluate(data, probability, threshold, split, audit):
    y = data["y"].to_numpy(dtype=float)
    keys = data["keys"]
    warned = probability >= threshold
    alert_order = np.argsort(keys[warned])
    alerts = keys[warned][alert_order]
    false_alarms = 0
    if len(alerts):
        starts = np.r_[0, np.flatnonzero(np.diff(alerts) != 1) + 1]
        false_alarms = int((np.maximum.reduceat(y[warned][alert_order], starts) == 0).sum())
    lo, hi = PERIODS[split]
    days = (pd.Timestamp(hi) - pd.Timestamp(lo)).days
    result = _rows(y, probability, threshold)
    result.update(coverage=_rate(len(y), audit["population_rows"]),
                  population_rows=audit["population_rows"],
                  population_known_labels=audit["population_known_labels"],
                  population_positive_rows=audit["population_positive_rows"],
                  population_positive_row_recall=_rate(result["tp"], audit["population_positive_rows"]),
                  false_alarm_episodes=false_alarms,
                  false_alarm_episodes_per_day=false_alarms / days,
                  alarm_day_denominator=days)
    result["history_cohorts"] = {}
    for cohort in ("complete", "partial"):
        mask = data["rows"].history_cohort.eq(cohort).to_numpy(dtype=bool)
        eligible_keys = keys[mask & (y == 1)]
        warned_keys = keys[mask & warned & (y == 1)]
        stats = _rows(y[mask], probability[mask], threshold)
        stats["events"] = _events(data["catalog"], eligible_keys, warned_keys)
        stats["row_sha256"] = signature(data["rows"].loc[mask], y[mask])
        result["history_cohorts"][cohort] = stats
    result["events"] = _events(data["catalog"], keys[y == 1], keys[warned & (y == 1)])
    result["population_sha256"] = data["population_sha256"]
    return result

