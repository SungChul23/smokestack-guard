'''
- D-Fire Segmentation 학습 데이터 만들기: SAM 2 마스크 -> YOLO 폴리곤 라벨, 사전 학습용과 IJmond 혼합용 설정 파일을 함께 씀
- D-Fire에는 박스 라벨만 존재해 윤곽 학습에 바로 사용하지 못함. SAM 2가 박스마다 만든 마스크를 윤곽선으로 바꿔야 사용 가능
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
from src.labels import read_label
from src.seg_labels import mask_to_polygons, polygon_line

SMOKE = 0

def parse_args():
    ap = argparse.ArgumentParser(description = "D-Fire SAM 2 마스크 -> YOLO Segmentation 데이터셋")
    ap.add_argument("--dfire", default = "data/dfire_detect", help = "images/<분할>, labels/<분할>이 있는 D-Fire Detection 데이터")
    ap.add_argument("--masks", default = "data/dfire_masks", help = "<분할>/masks/, <분할>/masks_info.csv가 있는 SAM 2 결과 폴더")
    ap.add_argument("--ijmond-lists", default = "data/ijmond_seg_yolo/lists", help = "혼합용 IJmond 목록 폴더")
    ap.add_argument("--out", default = "data/dfire_seg_yolo", help = "만들 데이터셋 폴더")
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

def build_split(split, dfire, masks, out, min_area):
    '''
        분할 하나: 이미지마다 라벨 파일. 연기 없는 이미지는 빈 라벨로 둠
    '''
    import cv2
    by_file = defaultdict(list)
    with open(masks / split / "masks_info.csv", encoding = "utf-8-sig") as f:
        for r in csv.DictReader(f):
            by_file[r["file"]].append(r["mask_file"])
    (out / "images" / split).mkdir(parents = True, exist_ok = True)
    (out / "labels" / split).mkdir(parents = True, exist_ok = True)
    n_img, n_poly, n_missing = 0, 0, 0
    for img in sorted((dfire / "images" / split).glob("*.jpg")):
        has_smoke = any(b[0] == SMOKE for b in read_label(dfire / "labels" / split / (img.stem + ".txt")))
        lines = []
        for mf in by_file.get(img.name, []):
            m = cv2.imread(str(masks / split / "masks" / mf), cv2.IMREAD_GRAYSCALE)
            h, w = m.shape[:2]
            lines += [polygon_line(p, w, h) for p in mask_to_polygons(m > 0, min_area = min_area)]
        if has_smoke and img.name not in by_file:
            n_missing += 1
        (out / "labels" / split / (img.stem + ".txt")).write_text("\n".join(lines), encoding = "utf-8")
        place(img, out / "images" / split / img.name)
        n_img += 1
        n_poly += len(lines)
    print(f"{split}: 이미지 {n_img}장, 폴리곤 {n_poly}개, 마스크 없는 연기 이미지 {n_missing}장")
    return n_missing

def main():
    a = parse_args()
    dfire, masks, out = resolve(a.dfire), resolve(a.masks), resolve(a.out)
    if (out / "labels").exists():                                       # 라벨을 덮어쓰지 않음
        sys.exit(f"[중단] 이미 있음: {out / 'labels'}  (다시 만들려면 직접 옮기거나 지운 뒤 실행)")
    missing = sum(build_split(s, dfire, masks, out, a.min_area) for s in ("train", "val"))
    if missing:
        print(f"[주의] 마스크가 없는 연기 이미지 {missing}장은 빈 라벨(배경)로 들어갔다. gen_masks_sam2.py가 끝까지 돌았는지 확인")

    ij = resolve(a.ijmond_lists).as_posix()
    (out / "data_dfire.yaml").write_text(
        f"# 후보 2 사전 학습: D-Fire SAM 2 마스크 (Detection D02와 같은 train/val 분할)\n"
        f"path: {out.as_posix()}\ntrain: images/train\nval: images/val\nnames:\n  0: smoke\n", encoding = "utf-8")
    (out / "data_mix.yaml").write_text(
        f"# 후보 3 혼합: D-Fire SAM 2 마스크 train + IJmond ft_train, 검증은 IJmond ft_val (S01과 같음)\n"
        f"path: {out.as_posix()}\ntrain:\n  - images/train\n  - {ij}/ft_train.txt\nval: {ij}/ft_val.txt\nnames:\n  0: smoke\n",
        encoding = "utf-8")
    print("저장:", out)

if __name__ == "__main__":
    main()
 