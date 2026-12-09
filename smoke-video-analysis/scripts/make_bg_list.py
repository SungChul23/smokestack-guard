'''
- 오경보 측정용 목록을 만든다: D-Fire test 중 연기, 불꽃이 없는 이미지 전부
'''
import argparse
import csv
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.negatives import all_negatives

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dfire-dir", default = "data/dfire_detect", help = "prepare_yolo_dataset.py가 만든 D-Fire 폴더")
    ap.add_argument("--out", default = "data/ijmond_detect_eval/lists/bg_dfire_test.txt", help = "만들 목록 파일")
    a = ap.parse_args()
    dfire = Path(a.dfire_dir)
    with open(dfire / "split_manifest.csv", encoding = "utf-8-sig") as f:
        stems = all_negatives(list(csv.DictReader(f)), "test")
    paths = [dfire / "images" / "test" / f"{s}.jpg" for s in stems]
    bad = [p for p in paths if not p.exists() or (dfire / "labels" / "test" / (p.stem + ".txt")).stat().st_size != 0]
    if bad:
        sys.exit(f"[중단] 이미지가 없거나 라벨일 비어 있지 않음 {len(bad)}장 (예: {bad[0]})" )

    out = Path(a.out)
    out.parent.mkdir(parents = True, exist_ok = True)
    out.write_text("\n".join(p.resolve().as_posix() for p in paths) + "\n", encoding = "utf-8")
    print(f"연기 없는 D-Fire 이미지 {len(paths)}장 -> {out}")

if __name__ == "__main__":
    main()