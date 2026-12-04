"""원천별 기존 평가와 평가 행 서명을 재사용한다."""
import hashlib
import json
import numpy as np

from legacy import load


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
        evaluation = load("evaluation", domestic=True)
        if split == "validation":
            points = evaluation.validation_points(data["y"], probability)
        result = evaluation.classification_metrics(data, probability, points, split)
    else:
        evaluation = load("v2.evaluation")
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

