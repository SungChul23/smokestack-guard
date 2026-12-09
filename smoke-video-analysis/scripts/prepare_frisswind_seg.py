'''
Frisswind 라벨로 YOLO Segmentation 데이터셋 생성
'''
import argparse
import csv
import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.boxes import to_pixel
from src.frisswind import seg_drop_files, clip_to_box
from src.labels import read_label
from src.seg_labels import mask_to_polygons, polygon_line

SMOKE = 0

def parse_args():
    ap = argparse.ArgumentParser(description = "FrisseWind 상자 + SAM 2 마스크 -> YOLO Segmentation 데이터셋")
    ap.add_argument("--label-dir", default = "data/frissewind/label", help = "images/, labels/, lists/가 있는 폴더")
    ap.add_argument("--masks", default = "data/frissewind/sam2_out", help = "masks/, masks_info.csv, review/review.csv가 있는 폴더")
    ap.add_argument("--ijmond-lists", default = "data/ijmond_seg_yolo/lists", help = "S07 학습·검증 목록 폴더")
    ap.add_argument("--out", default = "data/frissewind/seg_yolo", help = "만들 데이터셋 폴더")
    ap.add_argument("--min-area", type = int, default = 50, help = "이 픽셀 넓이보다 작은 조각은 버림")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def place(src, dst):
    '''
        이미지는 하드 링크, 안되면 복사
    '''
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)

def main():
    import cv2
    a = parse_args()
    label_dir, masks, out = resolve(a.label_dir), resolve(a.masks), resolve(a.out)
    if (out / "labels").exists():                                       # 라벨을 덮어쓰지 않음
        sys.exit(f"[중단] 이미 있음: {out / 'labels'}  (다시 만들려면 직접 옮기거나 지운 뒤 실행)")

    with open(masks / "review" / "review.csv", encoding = "utf-8-sig") as f:
        review = list(csv.DictReader(f))
    if any(not r["verdict"].strip() for r in review):
        sys.exit("[중단] review.csv에 verdict가 빈 행이 있음")
    drop = seg_drop_files(review)
    by_file = defaultdict(list)                                         # 이미지 -> [(연기 상자 순번, 마스크 파일)]
    with open(masks / "masks_info.csv", encoding = "utf-8-sig") as f:
        for r in csv.DictReader(f):
            by_file[r["file"]].append((int(r["box_idx"]), r["mask_file"]))

    for split in ("train", "val"):
        (out / "images" / split).mkdir(parents = True, exist_ok = True)
        (out / "labels" / split).mkdir(parents = True, exist_ok = True)
        names = [Path(p).name for p in (label_dir / "lists" / f"fw_{split}.txt").read_text(encoding = "utf-8").split()]
        n_img, n_pos, n_poly, n_drop, n_missing = 0, 0, 0, 0, 0
        for name in names:
            if name in drop:
                n_drop += 1
                continue
            smoke = [b[1:] for b in read_label(label_dir / "labels" / (Path(name).stem + ".txt")) if b[0] == SMOKE]
            lines = []
            for idx, mf in by_file.get(name, []):
                m = cv2.imread(str(masks / "masks" / mf), cv2.IMREAD_GRAYSCALE)
                h, w = m.shape[:2]
                px = to_pixel(smoke[idx], w, h)
                lines += [polygon_line(p, w, h) for p in mask_to_polygons(clip_to_box(m, px) > 0, min_area = a.min_area)]
            if smoke and not lines:                                     # 연기 이미지인데 폴리곤이 없으면 음성으로 잘못 들어감
                n_missing += 1
                continue
            (out / "labels" / split / (Path(name).stem + ".txt")).write_text("\n".join(lines), encoding = "utf-8")
            place(label_dir / "images" / name, out / "images" / split / name)
            n_img += 1
            n_pos += bool(smoke)
            n_poly += len(lines)
        print(f"{split}: 이미지 {n_img}장 (연기 {n_pos}, 없음 {n_img - n_pos}), 폴리곤 {n_poly}개, 검수 제외 {n_drop}장, 폴리곤 없는 연기 이미지 제외 {n_missing}장")

    ij = resolve(a.ijmond_lists).as_posix()
    (out / "data_s08.yaml").write_text(
        f"# S08: S07 데이터(kooks_2 + D-Fire 음성 300/75) + FrisseWind 2022~2023 (kofa1, hoogovens67, 날짜 분할). 2024 평가셋은 포함하지 않는다\n"
        f"path: {out.as_posix()}\ntrain:\n  - {ij}/ft_neg300_train.txt\n  - images/train\n"
        f"val:\n  - {ij}/ft_neg300_val.txt\n  - images/val\nnames:\n  0: smoke\n", encoding = "utf-8")
    print("저장:", out)

if __name__ == "__main__":
    main()