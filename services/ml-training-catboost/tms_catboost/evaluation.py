"""원천별 기존 평가와 평가 행 서명을 재사용한다."""
import hashlib
import json
import numpy as np

from .domestic import evaluation as domestic_evaluation
from .taiwan import evaluation as taiwan_evaluation


def signature(rows, y):
    records = rows[["stack_code", "item_code", "measured_at"]].copy()
    records["label"] = np.asarray(y)
    records["measured_at"] = records.measured_at.map(lambda value: value.isoformat())
    digest = hashlib.sha256()
    for record in records.itertuples(index=False, name=None):
        digest.update((json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
    return digest.hexdigest()


def evaluate_split(source, split, data, probability, points, population, catalog):
    if source == "ktms":
        evaluation = domestic_evaluation
        if split == "validation":
            points = evaluation.validation_points(data["y"], probability)
        result = evaluation.classification_metrics(data, probability, points, split)
        result["event_subgroups"] = _domestic_event_subgroups(data, probability, points["f2"], catalog)
    else:
        evaluation = taiwan_evaluation
        if split == "validation":
            points = evaluation.select_validation_points(data["y"], probability)
        result = evaluation.evaluate_rows(data, probability, points, population)
        result["events"] = evaluation.event_report(catalog, data["rows"], probability, points["f2"])
        result["warnings"] = evaluation.warning_bundles(
            data["rows"], data["y"], probability, points["f2"]
        )
    result["population_rows"] = population
    result["coverage"] = len(data["y"]) / population if population else None
    return result, points


def _domestic_event_subgroups(data, probability, threshold, catalog):
    """기존 NOx의 양성 적격 경고 규칙으로 전체 및 사건 하위 집단을 센다."""
    events = data["event_keys"]
    positive = data["y"].to_numpy() == 1
    eligible_keys = data["keys"][positive]
    warned_keys = data["keys"][positive & (probability >= threshold)]
    eligible = np.isin(events - 2, eligible_keys) | np.isin(events - 1, eligible_keys)
    warn60 = np.isin(events - 2, warned_keys)
    warn30 = np.isin(events - 1, warned_keys)
    ratio = catalog["ratio60"]
    groups = catalog["group"]
    subsets = {"all": np.ones(len(events), dtype=bool),
               **{group: groups == group for group in ("A", "B", "C")},
               "below50": ratio < 50, "50to70": (ratio >= 50) & (ratio < 70),
               "70to80": (ratio >= 70) & (ratio < 80),
               "80to90": (ratio >= 80) & (ratio < 90),
               "90plus": ratio >= 90, "unknown": ~np.isfinite(ratio)}
    result = {}
    for name, mask in subsets.items():
        count = int((eligible & mask).sum())
        detected = int(((warn60 | warn30) & mask).sum())
        result[name] = {
            "observed_events": int(mask.sum()), "eligible_events": count,
            "detected_events": detected, "event_recall": detected / count if count else None,
            "warning_60min_events": int((warn60 & mask).sum()),
            "warning_30min_events": int((warn30 & mask).sum()),
            "first_warning_30min_events": int((~warn60 & warn30 & mask).sum()),
        }
    return result

