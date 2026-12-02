"""V4 국내 실측 후속 모델의 SageMaker 실행 설정."""
import argparse
import json
from pathlib import Path
from uuid import uuid4

from config import ATHENA_DATABASE, ATHENA_TABLE, ATHENA_WORKGROUP, MODELS, SNAPSHOT_ID
from shared import submission as legacy


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", choices=tuple(MODELS), required=True)
    parser.add_argument("--output-s3-uri", default=legacy.DEFAULT_OUTPUT_URI,
                        type=legacy._output_s3_uri)
    parser.add_argument("--role-arn", type=legacy._role_arn, required=True)
    parser.add_argument("--instance-type", default=legacy.INSTANCE_TYPE)
    parser.add_argument("--max-run", type=int, default=legacy.DEFAULT_MAX_RUN)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args(argv)
    if args.max_run <= 0:
        parser.error("--max-run은 양수여야 합니다")

    token = uuid4().hex[:12]
    output_uri = f"{args.output_s3_uri}/ktms-only/{args.model_id}/{token}/"
    run_prefix = output_uri.removeprefix(f"s3://{legacy.MODEL_BUCKET}/").rstrip("/")
    source = Path(__file__).resolve().parents[1]
    entry = "ktms_only/train_entrypoint.py"
    requirements = "ktms_only/requirements.txt"
    job_name = f"e-ml-v4-{args.model_id.lower().replace('.', '-')}-{token}"
    settings = {
        "mode": "submit" if args.submit else "review_only",
        "model_id": args.model_id, "job_name_prefix": job_name,
        "athena_input": {"database": ATHENA_DATABASE, "table": ATHENA_TABLE,
                         "snapshot_id": str(SNAPSHOT_ID), "workgroup": ATHENA_WORKGROUP,
                         "region": legacy.REGION},
        "output_s3_uri": output_uri,
        "role_arn": args.role_arn, "image": legacy.TRAINING_IMAGE,
        "entry_script": entry, "requirements": requirements,
        "instance_type": args.instance_type, "instance_count": legacy.INSTANCE_COUNT,
        "max_run": args.max_run,
    }
    print(json.dumps(settings, ensure_ascii=False, indent=2), flush=True)
    if not args.submit:
        return settings

    from importlib.metadata import version
    if version("sagemaker").split(".")[0] != "3":
        raise RuntimeError("SageMaker SDK 3.x 필요")
    import boto3
    from sagemaker.train import ModelTrainer
    from sagemaker.core.helper.session_helper import Session
    from sagemaker.core.shapes import StoppingCondition
    from sagemaker.core.training.configs import Compute, OutputDataConfig, SourceCode

    session = Session(boto_session=boto3.Session(region_name=legacy.REGION),
                      default_bucket=legacy.MODEL_BUCKET,
                      default_bucket_prefix=f"{run_prefix}/source")
    trainer = ModelTrainer(
        training_image=legacy.TRAINING_IMAGE,
        role=args.role_arn,
        sagemaker_session=session,
        source_code=SourceCode(source_dir=str(source), entry_script=entry, requirements=requirements),
        compute=Compute(instance_type=args.instance_type, instance_count=legacy.INSTANCE_COUNT,
                        enable_managed_spot_training=False),
        stopping_condition=StoppingCondition(max_runtime_in_seconds=args.max_run),
        output_data_config=OutputDataConfig(s3_output_path=output_uri),
        hyperparameters={"model-id": args.model_id},
        environment={"AWS_DEFAULT_REGION": legacy.REGION, "AWS_REGION": legacy.REGION},
        base_job_name=job_name,
        tags=[{"key": "issue", "value": "101"}, {"key": "model_id", "value": args.model_id}],
    )
    return trainer.train(wait=False)


if __name__ == "__main__":
    main()

