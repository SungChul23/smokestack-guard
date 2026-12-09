'''
- sagemaker 학습 작ㄷ업 안에서 실행되는 진입 스크립트: 데이터 묶음을 풀고, 로컬 경로를 컨테이너 경로로 바꾼 뒤 YOLO 학습
- 로컬에서 쓰던 데이터 설정에는 절대 경로가 들어 있어 클라우드에서 그대로 사용 불가
- 경로만 바꿔 데이터, 같은 설정으로 학습
'''
import argparse
import os
import shutil
import tarfile
from pathlib import Path

DATA_DIR = Path(os.environ.get("SM_CHANNEL_DATA", "/opt/ml/inuput/data/data"))
MODEL_DIR = Path(os.environ.get("SM_MODEL_DIR", "/opt/ml/model"))
WORK = Path("/tmp/work")

def parse_arge():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local-root", required = True, help = "묶을 때의 로컬 프로젝트 경로 (yaml·목록 안의 C:/... 부분)")
    ap.add_argument("--data", required = True, help = "프로젝트 기준 data yaml 경로 (예: data/dfire_seg_yolo/data_dfire.yaml)")
    ap.add_argument("--model", default = "yolo11n-seg.pt")
    ap.add_argument("--epochs", type = int, default = 30)
    ap.add_argument("--patience", type = int, default = 10)
    ap.add_argument("--batch", type = int, default = 8)
    ap.add_argument("--imgsz", type = int, default = 640)
    ap.add_argument("--workers", type = int, default = 4)
    ap.add_argument("--seed", type = int, default = 0)
    ap.add_argument("--name", required = True)
    ap.add_argument("--fraction", type = float, default = 1.0, help = "학습 이미지 중 이 비율만 사용 (시험 작업용)")
    return ap.parse_known_args()[0]

def rewrite_paths(root, old, new):
    '''
        yaml과 목록 txt 안의 로컬 경로를 컨테이너 경로로 바꿈
    '''
    n = 0
    for p in list(root.rglob("*.yaml")) + list(root.rglob("lists/*.txt")):
        text = p.read_text(encoding = "utf-8")
        if old in text:
            p.write_text(text.replace(old, new), encoding = "utf-8")
            n += 1
    return n

def main():
    a = parse_arge()
    WORK.mkdir(parents = True, exist_ok = True)
    for tar in sorted(DATA_DIR.glob("*.tar")):
        print("풀기: ", tar.name, flush = True)
        with tarfile.open(tar) as t:
            t.extractall(WORK)
    print("경로 바꾼 파일: ", rewrite_paths(WORK, a.local_root.rstrip("/"), WORK.as_posix()), "개", flush = True)

    from ultralytics import YOLO
    yolo = YOLO(a.model)
    yolo.train(data = str(WORK / a.data), epochs = a.epochs, patience = a.patience, batch = a.batch, 
               imgsz = a.imgsz, workers = a.workers, seed = a.seed, fraction = a.fraction, project = str(WORK / "runs"), name = a.name, exist_ok = True)
    out = MODEL_DIR / a.name
    shutil.copytree(yolo.trainer.save_dir, out, dirs_exist_ok = True)
    print("결과: ", out, flush = True)

if __name__ == "__main__":
    main()