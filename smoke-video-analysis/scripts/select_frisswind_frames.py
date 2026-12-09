'''
- 추출한 Frisswind프레임에서 라벨링할 프레임을 고르고, 날짜 단위로 학습/검증을 정함
- 고른 이미지를 라벨링 폴더로 복사하고 selection.csv에 기록
- 고르는데 모델을 사용하지 않음
'''
import argparse
import csv
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.frisswind import pick_frames, split_by_date

def parse_args():
    ap = argparse.ArgumentParser(description = "라벨링할 FrisseWind 프레임 고르기")
    ap.add_argument("--frames-dir", default = "data/frissewind/frames", help = "프레임과 manifest.csv 폴더")
    ap.add_argument("--out-dir", default = "data/frissewind/label", help = "라벨링용 이미지와 selection.csv를 둘 폴더")
    ap.add_argument("--per-video", type = int, default = 1, help = "영상마다 고를 프레임 수")
    ap.add_argument("--val-frac", type = float, default = 0.2, help = "검증으로 보낼 날짜 비율")
    ap.add_argument("--seed", type = int, default = 0, help = "날짜 분할 시드")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def main():
    a = parse_args()
    frames_dir, out_dir = resolve(a.frames_dir), resolve(a.out_dir)
    with open(frames_dir / "manifest.csv", encoding = "utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    picked = pick_frames(rows, per_video = a.per_video)
    split = split_by_date([r["date"] for r in picked], val_frac = a.val_frac, seed = a.seed)

    img_dir = out_dir / "images"
    img_dir.mkdir(parents = True, exist_ok = True)
    with open(out_dir / "selection.csv", "w", newline = "", encoding = "utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames = ["file", "cam", "date", "video_id", "t", "split"])
        w.writeheader()
        for r in picked:
            shutil.copy2(frames_dir / r["file"], img_dir / r["file"])
            w.writerow({"file": r["file"], "cam": r["cam"], "date": r["date"], "video_id": r["video_id"], "t": r["t"], "split": split[r["date"]]})

        cnt = Counter((r["cam"], split[r["date"]]) for r in picked)
        print(f"고른 프레임 {len(picked)}장 (영상 {len({r['video_id'] for r in picked})}개, 날짜 {len(split)}일)")
    for (cam, s), n in sorted(cnt.items()):
        print(f"  {cam} {s}: {n}장")
    print("저장:", img_dir, "/", out_dir / "selection.csv")

if __name__ == "__main__":
    main()