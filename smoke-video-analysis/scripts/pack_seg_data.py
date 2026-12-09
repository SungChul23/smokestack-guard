'''
- sagemaker로 보낼 segmentation 데이터 묶기: data/ 아래 여러 데이터셋 폴더를 tar 한 개로
'''
import argparse
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def parse_args():
    ap = argparse.ArgumentParser(description = "Segmentation 데이터 폴더들을 tar 하나로 묶기")
    ap.add_argument("--dirs", nargs = "+", default = ["data/dfire_seg_yolo", "data/ijmond_seg_yolo"], help = "묶을 폴더 (프로젝트 기준)")
    ap.add_argument("--out", default = "data/seg_data_v1.tar", help = "만들 tar 파일")
    return ap.parse_args()

def main():
    a = parse_args()
    out = ROOT / a.out
    if out.exists():
        sys.exit(f"[중단] 이미 있음: {out}")
    n = 0
    with tarfile.open(out, "w") as t:
        for d in a.dirs:
            for p in sorted((ROOT / d).rglob("*")):
                if p.is_file() and p.suffix != ".cache":
                    t.add(p, arcname = p.relative_to(ROOT).as_posix())
                    n += 1
    print(f"파일 {n}개 -> {out} ({out.stat().st_size / 2**30:.2f} GB)")
    print("로컬 프로젝트 경로 (실행 때 --local-root로 씀):", ROOT.as_posix())

if __name__ == "__main__":
    main()