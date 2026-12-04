"""CatBoost 로컬 아티팩트 탐색 규칙."""
from pathlib import Path

LOCAL_FOLDER = Path("version5") / "CatBoost"
REQUIRED_FILES = {"model.joblib", "metadata.json", "metrics.json", "evaluation_predictions.parquet"}


def local_model_root(tms_root, model_id):
    return Path(tms_root) / LOCAL_FOLDER / model_id


def find_model(tms_root, model_id, job_name=None):
    root = local_model_root(tms_root, model_id)
    candidates = [path.parent for path in root.rglob("model.joblib")
                  if all((path.parent / name).is_file() for name in REQUIRED_FILES)]
    if job_name:
        candidates = [path for path in candidates if job_name in path.relative_to(root).parts]
    if len(candidates) != 1:
        raise ValueError(f"{root}: 완전한 모델 아티팩트 {len(candidates)}건. 여러 실행이 있으면 Job 이름을 지정하세요.")
    return candidates[0]

