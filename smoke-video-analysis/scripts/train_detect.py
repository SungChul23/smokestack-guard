'''
- D-Fire 연기 Detection(YOLO11n) 학습 스크립트
'''
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def parse_args():
    '''
        학습 설정을 명령줄에서 받는다. 
        코드를 고치지 않고 값만 바꿔 실험하려는 목적.
    '''
    ap = argparse.ArgumentParser(description = "D-Fire 연기 Detection 학습 (YOLO11n)")
    ap.add_argument("--data", default = "data/dfire_detect/data.yaml", help = "data.yaml 경로")
    ap.add_argument("--model", default = "yolo11n.pt", help = "시작 가중치")
    ap.add_argument("--epochs", type = int, default = 50, help = "학습 에폭 수")
    ap.add_argument("--imgsz", type = int, default = 640, help = "입력 이미지 크기")
    ap.add_argument("--batch", type = int, default = 16, help = "배치 크기")
    ap.add_argument("--workers", type = int, default = 4, help = "데이터 로딩 프로세스 수")
    ap.add_argument("--patience", type = int, default = 20, help = "검증 성능이 이 에폭 동안 안 오르면 조기 종료")
    ap.add_argument("--device", default = "0", help = "GPU 번호 또는 cpu")
    ap.add_argument("--seed", type = int, default = 0, help = "재현을 위한 난수 시드")
    ap.add_argument("--name", default = "detect_yolo11n", help = "결과 폴더 이름")
    ap.add_argument("--project", default = "runs", help = "결과를 저장할 폴더")
    ap.add_argument("--resume", default = None, help = "끊긴 학습을 이어서 할 last.pt 경로")
    ap.add_argument("--dry-run", action = "store_true", help = "학습하지 않고 설정만 출력")
    return ap.parse_args()

def resolve(path_str):
    '''
        상대 경로를 프로젝트 폴더 기준 절대 경로로 바꿈
    '''
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def main():
    a = parse_args()
    data = resolve(a.data)
    if not a.resume and not data.exists():
        sys.exit(f"[중단] data.yaml이 없다: {data}\n먼저 script/prepare_yolo_dataset.py를 실행하라")

    model = Path(a.model)
    if model.parent == Path("."):
        model = ROOT / "weights" / model.name

    cfg = dict(
        data = str(data), epochs = a.epochs, imgsz = a.imgsz, batch = a.batch,
        workers = a.workers, patience = a.patience, device = a.device, 
        seed = a.seed, project = str(resolve(a.project)), name = a.name
    )
    resume = resolve(a.resume) if a.resume else None
    if resume and not resume.exists():
        sys.exit(f"[중단] 이어할 체크포인트가 없음: {resume}")
    if resume:
        print("이어서 학습: ", resume)
    else:
        print("모델: ", model)
        for k, v in cfg.items():
            print(f"  {k} = {v}")
    if a.dry_run:
        print("(dry-run: 학습하지 않았다)")
        return

    import torch
    if a.device != "cpu" and not torch.cuda.is_available():
        sys.exit("[중단] GPU(CUDA)를 쓸 수 없다. CUDA 빌드 PyTorch가 설치된 가상환경인지 확인")

    from ultralytics import YOLO
    if resume:
        yolo = YOLO(str(resume))
        yolo.train(resume = True)
    else:
        yolo = YOLO(str(model))
        yolo.train(**cfg)
    print("결과 폴더: ", yolo.trainer.save_dir)

if __name__ == "__main__":
    main()