"""완료된 CatBoost Job의 모델을 version5/CatBoost에 실행별로 저장한다."""
import argparse
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory

from tms_catboost.config import MODEL_BUCKET, MODELS, OUTPUT_PREFIX, REGION, job_name_prefix
from model_paths import REQUIRED_FILES, local_model_root


def find_job(client, model_id, job_name):
    prefix = f"s3://{MODEL_BUCKET}/{OUTPUT_PREFIX}/{model_id}/"
    if job_name:
        jobs = [job_name]
    else:
        page = client.list_training_jobs(
            NameContains=job_name_prefix(model_id), StatusEquals="Completed",
            SortBy="CreationTime", SortOrder="Descending", MaxResults=20,
        )
        jobs = [item["TrainingJobName"] for item in page["TrainingJobSummaries"]]
    for name in jobs:
        job = client.describe_training_job(TrainingJobName=name)
        uri = job.get("ModelArtifacts", {}).get("S3ModelArtifacts", "")
        if job["TrainingJobStatus"] == "Completed" and uri.startswith(prefix) and uri.endswith("/model.tar.gz"):
            return name, uri
    raise ValueError(f"{model_id}: 신규 S3 경로에서 완료된 학습 결과를 찾지 못했습니다")


def download(model_id, job_name, tms_root):
    import boto3

    session = boto3.Session(region_name=REGION)
    name, uri = find_job(session.client("sagemaker"), model_id, job_name)
    root = local_model_root(tms_root, model_id)
    target = root / name
    if target.exists():
        raise FileExistsError(f"기존 실행 결과가 있습니다: {target}")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".download-", dir=root) as work:
        staging = Path(work)
        archive = staging / "model.tar.gz"
        session.client("s3").download_file(MODEL_BUCKET, uri.removeprefix(f"s3://{MODEL_BUCKET}/"), str(archive))
        extracted = staging / "extracted"
        with tarfile.open(archive, "r:gz") as bundle:
            members = bundle.getmembers()
            if any(not (item.isfile() or item.isdir()) or "\\" in item.name or ":" in item.name
                   for item in members):
                raise ValueError("모델 압축에 지원하지 않는 항목이 있습니다")
            bundle.extractall(extracted, members=members, filter="data")
        candidates = [path.parent for path in extracted.rglob("model.joblib")]
        if len(candidates) != 1 or not all((candidates[0] / file).is_file() for file in REQUIRED_FILES):
            raise ValueError("모델 압축에 필수 아티팩트 세트가 없습니다")
        artifact = candidates[0]
        metadata = json.loads((artifact / "metadata.json").read_text(encoding="utf-8-sig"))
        if metadata.get("model_id") != model_id or metadata.get("algorithm") != "catboost":
            raise ValueError("모델 ID 또는 알고리즘이 일치하지 않습니다")
        if target.exists():
            raise FileExistsError(f"기존 실행 결과가 있습니다: {target}")
        artifact.rename(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", required=True, choices=tuple(MODELS))
    parser.add_argument("--job-name", help="생략 시 신규 경로의 최근 완료 Job 사용")
    parser.add_argument("--tms-root", type=Path, default=Path.home() / "Desktop" / "tms-test")
    args = parser.parse_args()
    print(download(args.model_id, args.job_name, args.tms_root))


if __name__ == "__main__":
    main()

