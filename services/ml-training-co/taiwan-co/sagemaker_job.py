"""#115 CO 회귀 SageMaker 제출과 로컬 소스 패키징."""
import argparse
import json
from importlib.metadata import version
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from tms_co.config import ML_READY_ROOT, MODEL_BUCKET, MODELS, OUTPUT_URI, REGION
from tms_co.config import ATHENA_DATABASE, ATHENA_TABLE, ATHENA_WORKGROUP, SNAPSHOT_ID


SOURCE = Path(__file__).resolve().parent
ENTRY_SCRIPT = "train_entrypoint.py"
REQUIREMENTS = "requirements.txt"
INSTANCE_TYPE = "ml.m5.xlarge"
INSTANCE_COUNT = 1
DEFAULT_MAX_RUN = 3600
TRAINING_IMAGE = (
    "366743142698.dkr.ecr.ap-northeast-2.amazonaws.com/"
    "sagemaker-scikit-learn:1.9-0"
)


def _s3_uri(value):
    """일반 버킷 URI 검증. 대만 읽기 입력은 A 경로를 재사용한다."""
    parsed = urlsplit(value)
    bucket = parsed.netloc
    if (parsed.scheme != "s3"
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
        or ".." in bucket or ".-" in bucket or "-." in bucket
        or re.fullmatch(r"\d+\.\d+\.\d+\.\d+", bucket)
        or parsed.query or parsed.fragment or any(c.isspace() for c in value)):
        raise argparse.ArgumentTypeError("일반 버킷의 s3://bucket/path 형식이 필요합니다")
    parts = parsed.path.strip("/").split("/")
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise argparse.ArgumentTypeError("빈 경로·상대 경로 요소를 사용할 수 없습니다")
    return value.rstrip("/")


def _role_arn(value):
    if not re.fullmatch(
        r"arn:aws:iam::\d{12}:role/(?:[A-Za-z0-9_+=,.@-]+/)*[A-Za-z0-9_+=,.@-]{1,64}", value
    ):
        raise argparse.ArgumentTypeError("유효한 IAM Role ARN이 필요합니다")
    return value


def build_source_archive(archive):
    files = [SOURCE / ENTRY_SCRIPT, SOURCE / REQUIREMENTS]
    files.extend(sorted((SOURCE / "tms_co").rglob("*.py")))
    with tarfile.open(archive, "x:gz") as bundle:
        for path in files:
            bundle.add(path, arcname=path.relative_to(SOURCE).as_posix(), recursive=False)


def main(argv=None):
    version_root = OUTPUT_URI
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", choices=tuple(MODELS), required=True)
    parser.add_argument("--output-s3-uri", default=version_root, type=_s3_uri)
    parser.add_argument("--input-s3-uri", required=True, type=_s3_uri)
    parser.add_argument("--role-arn", type=_role_arn, required=True)
    parser.add_argument("--instance-type", default=INSTANCE_TYPE)
    parser.add_argument("--max-run", type=int, default=DEFAULT_MAX_RUN)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(re.escape(ML_READY_ROOT) + r"/[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.input_s3_uri):
        parser.error(f"대만 CO 전용 입력은 {ML_READY_ROOT}/<실행 ID>여야 합니다")
    if args.max_run <= 0:
        parser.error("--max-run은 양수여야 합니다")
    if args.output_s3_uri != version_root and not args.output_s3_uri.startswith(version_root + "/"):
        parser.error(f"출력은 {version_root}/ 하위여야 합니다")

    token = uuid4().hex[:12]
    model_uri = f"{args.output_s3_uri}/{args.model_id}"
    input_prefix = f"{model_uri.removeprefix(f's3://{MODEL_BUCKET}/')}/input"
    output_uri = f"{model_uri}/output/{token}/"
    job_name = f"e-ml-co-{args.model_id.lower().replace('.', '-')}-{token}"
    settings = {
        "train_input_s3_uri": args.input_s3_uri + "/",
        "mode": "submit" if args.submit else "review_only", "model_id": args.model_id,
        "job_name_prefix": job_name, "output_s3_uri": output_uri, "role_arn": args.role_arn,
        "source_input_s3_prefix": f"{model_uri}/input/",
        "image": TRAINING_IMAGE, "entry_script": ENTRY_SCRIPT, "requirements": REQUIREMENTS,
        "instance_type": args.instance_type, "instance_count": INSTANCE_COUNT, "max_run": args.max_run,
    }
    settings["athena_input"] = {"database": ATHENA_DATABASE, "table": ATHENA_TABLE,
                                "snapshot_id": str(SNAPSHOT_ID), "workgroup": ATHENA_WORKGROUP,
                                "region": REGION}
    print(json.dumps(settings, ensure_ascii=False, indent=2), flush=True)
    if not args.submit:
        return settings

    if version("sagemaker").split(".")[0] != "3":
        raise RuntimeError("SageMaker SDK 3.x 필요")
    import boto3
    from sagemaker.train import ModelTrainer
    from sagemaker.core.helper.session_helper import Session
    from sagemaker.core.shapes import StoppingCondition
    from sagemaker.core.training.configs import Compute, InputData, OutputDataConfig, SourceCode

    session = Session(boto_session=boto3.Session(region_name=REGION),
                      default_bucket=MODEL_BUCKET, default_bucket_prefix=input_prefix)
    hyperparameters = {"model-id": args.model_id, "input-uri": args.input_s3_uri + "/"}
    with TemporaryDirectory(prefix="tms-co-source-") as directory:
        archive = Path(directory) / "co-source.tar.gz"
        build_source_archive(archive)
        trainer = ModelTrainer(
            training_image=TRAINING_IMAGE, role=args.role_arn, sagemaker_session=session,
            source_code=SourceCode(source_dir=str(archive), entry_script=ENTRY_SCRIPT, requirements=REQUIREMENTS),
            compute=Compute(instance_type=args.instance_type, instance_count=INSTANCE_COUNT,
                            enable_managed_spot_training=False),
            stopping_condition=StoppingCondition(max_runtime_in_seconds=args.max_run),
            output_data_config=OutputDataConfig(s3_output_path=output_uri),
            hyperparameters=hyperparameters,
            environment={"AWS_DEFAULT_REGION": REGION, "AWS_REGION": REGION},
            base_job_name=job_name,
            tags=[{"key": "issue", "value": "115"}, {"key": "model_id", "value": args.model_id}],
        )
        return trainer.train(input_data_config=[
            InputData(channel_name="train", data_source=args.input_s3_uri + "/")
        ], wait=False)


if __name__ == "__main__":
    main()

