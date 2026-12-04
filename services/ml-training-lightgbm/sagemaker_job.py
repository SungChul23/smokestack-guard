"""#103 V5.0 LightGBM SageMaker 제출과 로컬 소스 패키징."""
import argparse
import json
from importlib.metadata import version
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
from uuid import uuid4

from config import ATHENA_DATABASE, ATHENA_TABLE, ATHENA_WORKGROUP, CEMS_INPUT_URI, MODELS, REGION, SNAPSHOT_ID
from legacy import B_ROOT, load

SOURCE = Path(__file__).resolve().parent
ENTRY_SCRIPT = "ml-training-lightgbm/train_entrypoint.py"
REQUIREMENTS = "ml-training-lightgbm/requirements.txt"
LEGACY_FILES = (
    "config.py", "contract.py", "dataset.py", "evaluation.py", "monitoring.py", "sagemaker_job.py",
    "ktms_only/config.py", "ktms_only/contract.py", "ktms_only/dataset.py",
    "ktms_only/evaluation.py", "ktms_only/shared.py",
    "v2/config.py", "v2/contract.py", "v2/dataset.py", "v2/evaluation.py",
)


def stage_source(destination):
    for path in sorted(SOURCE.glob("*.py")) + [SOURCE / "requirements.txt"]:
        target = destination / SOURCE.name / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(path, target)
    for name in LEGACY_FILES:
        target = destination / B_ROOT.name / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(B_ROOT / name, target)


def main(argv=None):
    legacy = load("sagemaker_job")
    version_root = f"s3://{legacy.MODEL_BUCKET}/e-ml-training-5"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", choices=tuple(MODELS), required=True)
    parser.add_argument("--output-s3-uri", default=version_root, type=legacy._s3_uri)
    parser.add_argument("--role-arn", type=legacy._role_arn, required=True)
    parser.add_argument("--instance-type", default=legacy.INSTANCE_TYPE)
    parser.add_argument("--max-run", type=int, default=legacy.DEFAULT_MAX_RUN)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args(argv)
    if args.max_run <= 0:
        parser.error("--max-run은 양수여야 합니다")
    if args.output_s3_uri != version_root and not args.output_s3_uri.startswith(version_root + "/"):
        parser.error(f"출력은 {version_root}/ 하위여야 합니다")

    cfg = MODELS[args.model_id]
    is_taiwan = cfg["source"] == "tw_cems"
    token = uuid4().hex[:12]
    output_uri = f"{args.output_s3_uri}/{args.model_id}/{token}/"
    run_prefix = output_uri.removeprefix(f"s3://{legacy.MODEL_BUCKET}/").rstrip("/")
    job_name = f"e-ml-v5-{args.model_id.lower().replace('.', '-')}-{token}"
    settings = {
        "mode": "submit" if args.submit else "review_only", "model_id": args.model_id,
        "job_name_prefix": job_name, "output_s3_uri": output_uri, "role_arn": args.role_arn,
        "image": legacy.TRAINING_IMAGE, "entry_script": ENTRY_SCRIPT, "requirements": REQUIREMENTS,
        "instance_type": args.instance_type, "instance_count": legacy.INSTANCE_COUNT, "max_run": args.max_run,
    }
    if is_taiwan:
        settings["input_s3_uri"] = CEMS_INPUT_URI
    else:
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
                      default_bucket=legacy.MODEL_BUCKET, default_bucket_prefix=f"{run_prefix}/source")
    hyperparameters = {"model-id": args.model_id}
    if is_taiwan:
        hyperparameters["confirm-normalized-silver"] = "true"
    with TemporaryDirectory(prefix="tms-lightgbm-source-") as directory:
        stage_source(Path(directory))
        trainer = ModelTrainer(
            training_image=legacy.TRAINING_IMAGE, role=args.role_arn, sagemaker_session=session,
            source_code=SourceCode(source_dir=directory, entry_script=ENTRY_SCRIPT, requirements=REQUIREMENTS),
            compute=Compute(instance_type=args.instance_type, instance_count=legacy.INSTANCE_COUNT,
                            enable_managed_spot_training=False),
            stopping_condition=StoppingCondition(max_runtime_in_seconds=args.max_run),
            output_data_config=OutputDataConfig(s3_output_path=output_uri),
            hyperparameters=hyperparameters,
            environment={"AWS_DEFAULT_REGION": REGION, "AWS_REGION": REGION},
            base_job_name=job_name,
            tags=[{"key": "issue", "value": "103"}, {"key": "model_id", "value": args.model_id}],
        )
        if is_taiwan:
            return trainer.train(
                input_data_config=[InputData(channel_name="train", data_source=CEMS_INPUT_URI)], wait=False
            )
        return trainer.train(wait=False)


if __name__ == "__main__":
    main()

