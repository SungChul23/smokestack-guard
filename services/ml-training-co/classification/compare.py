"""두 CO 분류 결과의 평가 모집단을 검증하고 비교표를 출력한다."""
import argparse
import json
from pathlib import Path


def compare(c1, c2):
    runs = []
    for model_id, folder in (("C1-C", c1), ("C2-C", c2)):
        metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        if metadata["model_id"] != model_id:
            raise ValueError(f"{model_id} 결과 폴더가 필요합니다")
        runs.append((metadata, json.loads((folder / "metrics.json").read_text(encoding="utf-8"))))
    left, right = runs
    for field in ("timezone", "periods_end_exclusive", "embargo_minutes", "feature_columns", "label_column"):
        if left[0][field] != right[0][field]:
            raise ValueError(f"비교 계약 불일치: {field}")
    if left[0]["athena_input"]["snapshot_id"] != right[0]["athena_input"]["snapshot_id"]:
        raise ValueError("Snapshot 불일치")
    result = {}
    for split in ("validation", "test"):
        a, b = left[1][split], right[1][split]
        x, y = a["history_cohorts"]["complete"], b["history_cohorts"]["complete"]
        if x["row_sha256"] != y["row_sha256"] or a["population_sha256"] != b["population_sha256"]:
            raise ValueError(f"{split}: 공통 완전 이력 또는 모집단 관측 키·라벨 불일치")
        result[split] = {
            "common_complete": {"C1-C": x, "C2-C": y},
            "population": {name: {k: row[k] for k in (
                "coverage", "population_rows", "population_positive_row_recall", "events",
                "false_alarm_episodes", "false_alarm_episodes_per_day"
            )} for name, row in (("C1-C", a), ("C2-C", b))},
            "partial_only": b["history_cohorts"]["partial"],
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c1", type=Path)
    parser.add_argument("c2", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.c1, args.c2), ensure_ascii=False, indent=2))

