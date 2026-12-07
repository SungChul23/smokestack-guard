'''
- sagemaker 학습 작업 시작: 로컬 코드와 S3의 데이터 묶음으로 GPU 학습
'''
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGION = "ap-northeast-2"
ROLE = "arn:aws:iam::952900391026:role/service-role/AmazonSageMaker-ExecutionRole-20261104T140492"
BUCKET = "smokestack-vision-sagemaker-952900391026"
PREFIX = "smoke-seg"
INSTANCE = "ml.g4dn.xlarge"

'''
- SageMaker 학습 작업 시작 (SageMaker Python SDK v3, ModelTrainer): 로컬 cloud_train/ 코드와 S3의 데이터 묶음으로 GPU 학습
- 딥러닝에서 왜 필요한가: 로컬 노트북 GPU(4GB)로 수 시간 걸리는 학습을 클라우드 GPU에서 돌리고, 로컬은 다른 실험에 쓴다
- 이 스크립트는 SageMaker SDK가 설치된 별도 가상환경(.venv-sm)에서 실행한다
'''
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGION = "ap-northeast-2"
ROLE = "arn:aws:iam::952900391026:role/service-role/AmazonSageMaker-ExecutionRole-20261104T140492"   # 팀 공용 실행 역할
BUCKET = "smokestack-vision-sagemaker-952900391026"                                                   # 영상·이미지 학습 전용 버킷 (이름의 sagemaker는 실행 역할 권한 조건)
PREFIX = "smoke-seg"                                                                                   # 과제별 경로: data/, code/, output/
INSTANCE = "ml.g4dn.xlarge"

def parse_args():
    ap = argparse.ArgumentParser(description = "SageMaker로 YOLO Segmentation 학습 시작")
    ap.add_argument("--name", required = True, help = "실험 이름 (작업 이름과 결과 폴더에 씀)")
    ap.add_argument("--data", required = True, help = "프로젝트 기준 data yaml (예: data/dfire_seg_yolo/data_dfire.yaml)")
    ap.add_argument("--data-s3", default = f"s3://{BUCKET}/{PREFIX}/data/seg_data_v1.tar", help = "데이터 묶음 S3 경로")
    ap.add_argument("--local-root", required = True, help = "pack_seg_data.py가 출력한 로컬 프로젝트 경로")
    ap.add_argument("--model", default = "yolo11n-seg.pt")
    ap.add_argument("--epochs", type = int, default = 30)
    ap.add_argument("--patience", type = int, default = 10)
    ap.add_argument("--batch", type = int, default = 8)
    ap.add_argument("--fraction", type = float, default = 1.0, help = "시험 작업이면 0.02처럼 작게")
    ap.add_argument("--max-hours", type = float, default = 6, help = "이 시간을 넘으면 작업을 멈춤 (비용 상한)")
    ap.add_argument("--dry-run", action = "store_true", help = "작업을 만들지 않고 설정만 출력")
    return ap.parse_args()

def main():
    a = parse_args()
    from sagemaker.core import image_uris
    from sagemaker.train import ModelTrainer
    from sagemaker.train.configs import Compute, InputData, OutputDataConfig, SourceCode, StoppingCondition

    image = image_uris.retrieve(framework = "pytorch", region = REGION, version = "2.6", py_version = "py312", 
                                instance_type = INSTANCE, image_scope = "training")

    hp = {"local-root": a.local_root, "data": a.data, "model": a.model, "epochs": a.epochs,
          "patience": a.patience, "batch": a.batch, "name": a.name, "fraction": a.fraction}
    print("이미지: ", image)
    print("데이터: ", a.data_s3)
    print("설정: ", hp)
    print(f"인스턴스 {INSTANCE}, 최대 {a.max_hours}시간, 결과 s3://{BUCKET}/{PREFIX}/output/")
    if a.dry_run:
        print("(dry-run: 작업을 만들지 않았다)")
        return

    trainer = ModelTrainer(
        training_image = image,
        source_code = SourceCode(source_dir = str(ROOT / "cloud_train"), entry_script = "sm_entry.py", requirements = "requirements.txt"),
        compute = Compute(instance_type = INSTANCE, instance_count = 1, volume_size_in_gb = 30),
        role = ROLE,
        base_job_name = f"b-{PREFIX}-{a.name}".replace("_", "-")[:50],
        hyperparameters = hp,
        stopping_condition = StoppingCondition(max_runtime_in_seconds = int(a.max_hours * 3600)),
        output_data_config = OutputDataConfig(s3_output_path = f"s3://{BUCKET}/{PREFIX}/output/"),
        input_s3_key_prefix = f"{PREFIX}/code"
    )
    job = trainer.train(input_data_config = [InputData(channel_name = "data", data_source = a.data_s3)], wait = False)
    print("작업 시작:", getattr(job, "training_job_name", job))
    print("진행 확인: SageMaker 콘솔 > 학습 > 학습 작업, 또는 aws sagemaker describe-training-job")

if __name__ == "__main__":
    main()