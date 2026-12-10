'''
- SageMaker 학습 작업 안에서 실행: 데이터 묶음에서 D-Fire 폴더만 풀고 U-Net 학습(train_unet.py)을 그대로 실행 (U02 사전 학습)
- 결과(weights/, results.csv)를 /opt/ml/model 아래에 두면 작업이 끝날 때 S3 model.tar.gz로 올라감
'''
import argparse
import os
import subprocess
import sys
import tarfile
from pathlib import Path

DATA_DIR = Path(os.environ.get("SM_CHANNEL_DATA", "/opt/ml/input/data/data"))
MODEL_DIR = Path(os.environ.get("SM_MODEL_DIR", "/opt/ml/model"))
WORK = Path(os.environ.get("WORK_DIR", "/tmp/work"))
HERE = Path(__file__).resolve().parent            # 올린 코드 폴더 (scripts/, src/가 함께 있음)

def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required = True, help = "결과 폴더 이름")
    ap.add_argument("--prefix", default = "data/dfire_seg_yolo/", help = "묶음에서 이 경로 아래만 풂")
    ap.add_argument("--train-dir", default = "data/dfire_seg_yolo/images/train")
    ap.add_argument("--val-dir", default = "data/dfire_seg_yolo/images/val")
    ap.add_argument("--epochs", type = int, default = 30)
    ap.add_argument("--batch", type = int, default = 8)
    ap.add_argument("--lr", type = float, default = 1e-4)
    ap.add_argument("--workers", type = int, default = 4)
    ap.add_argument("--limit", type = int, default = 0, help = "시험 작업이면 200처럼 작게")
    return ap.parse_known_args()[0]

def main():
    a = parse_args()
    WORK.mkdir(parents = True, exist_ok = True)
    for tar in sorted(DATA_DIR.glob("*.tar")):
        with tarfile.open(tar) as t:
            members = [m for m in t.getmembers() if m.name.startswith(a.prefix)]
            print(f"풀기: {tar.name}에서 {len(members)}개", flush = True)
            t.extractall(WORK, members = members, filter = "data")

    cmd = [sys.executable, str(HERE / "scripts" / "train_unet.py"),
           "--train", str(WORK / a.train_dir), "--val", str(WORK / a.val_dir), "--out", str(MODEL_DIR / a.name),
           "--epochs", str(a.epochs), "--patience", str(a.epochs),                 # 조기 종료 없이 끝까지
           "--batch", str(a.batch), "--lr", str(a.lr), "--aug", "yolo",
           "--no-cache", "--workers", str(a.workers), "--limit", str(a.limit)]
    print("실행:", " ".join(cmd), flush = True)
    # PYTHONUNBUFFERED: epoch 출력이 CloudWatch 로그에 바로 보이게
    subprocess.run(cmd, check = True, env = {**os.environ, "PYTHONUNBUFFERED": "1"})

if __name__ == "__main__":
    main()