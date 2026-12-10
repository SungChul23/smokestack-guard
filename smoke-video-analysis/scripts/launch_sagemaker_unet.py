'''
- SageMaker로 U-Net 사전 학습(U02-pre) 시작: 필요한 코드만 임시 폴더에 모아 올리고, S3의 seg_data_v1.tar(D-Fire SAM 2 마스크 포함)로 학습
- 계정·역할·버킷·인스턴스는 launch_sagemaker.py(YOLO용)와 같은 값을 씀
- .venv-sm에서 실행
'''
import argparse
import shutil
import tempfile
from pathlib import Path

from launch_sagemaker import BUCKET, INSTANCE, PREFIX, REGION, ROLE

ROOT = Path(__file__).resolve().parents[1]
SRC_FILES = ["__init__.py", "seg_eval.py", "unet_aug.py", "unet_infer.py", "unet_seg.py"]     # train_unet.py가 쓰는 모듈

def parse_args():
    ap = argparse.ArgumentParser(description = "SageMaker로 U-Net 사전 학습 시작")
    ap.add_argument("--name", required = True, help = "실험 이름 (작업 이름과 결과 폴더에 씀)")
    ap.add_argument("--data-s3", default = f"s3://{BUCKET}/{PREFIX}/data/seg_data_v1.tar")
    ap.add_argument("--epochs", type = int, default = 30)
    ap.add_argument("--limit", type = int, default = 0, help = "시험 작업이면 200처럼 작게")
    ap.add_argument("--max-hours", type = float, default = 8, help = "이 시간을 넘으면 작업을 멈춤 (비용 상한)")
    ap.add_argument("--dry-run", action = "store_true", help = "작업을 만들지 않고 올릴 파일과 설정만 출력")
    return ap.parse_args()

def stage_code(dst):
    '''
        올릴 코드만 dst에 모음: 진입 스크립트, 학습 스크립트, 학습이 쓰는 src 모듈, 설치할 패키지 목록
    '''
    (dst / "scripts").mkdir()
    (dst / "src").mkdir()
    shutil.copy(ROOT / "cloud_train" / "sm_unet_entry.py", dst)
    shutil.copy(ROOT / "scripts" / "train_unet.py", dst / "scripts")
    for f in SRC_FILES:
        shutil.copy(ROOT / "src" / f, dst / "src")
    (dst / "requirements.txt").write_text("segmentation-models-pytorch==0.6.0\n", encoding = "utf-8")
    return sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())

def main():
    a = parse_args()
    hp = {"name": a.name, "epochs": a.epochs, "limit": a.limit}
    with tempfile.TemporaryDirectory() as tmp:
        files = stage_code(Path(tmp))
        print("올릴 코드:", files)
        print("데이터:", a.data_s3)
        print("설정:", hp)
        print(f"인스턴스 {INSTANCE}, 최대 {a.max_hours}시간, 결과 s3://{BUCKET}/{PREFIX}/output/")
        if a.dry_run:
            print("(dry-run: 작업을 만들지 않았다)")
            return

        from sagemaker.core import image_uris
        from sagemaker.train import ModelTrainer
        from sagemaker.train.configs import Compute, InputData, OutputDataConfig, SourceCode, StoppingCondition

        image = image_uris.retrieve(framework = "pytorch", region = REGION, version = "2.6", py_version = "py312",
                                    instance_type = INSTANCE, image_scope = "training")
        print("이미지:", image)
        trainer = ModelTrainer(
            training_image = image,
            source_code = SourceCode(source_dir = tmp, entry_script = "sm_unet_entry.py", requirements = "requirements.txt"),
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

if __name__ == "__main__":
    main()