'''
- IJmond Segmentation 학습 데이터 만들기: 정답 마스크 -> YOLO 폴리곤 라벨, Detection과 같은 분할 목록으로 data yaml 작성
'''
import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.ijmond import binarize
from src.seg_labels import mask_to_polygons, polygon_line

LISTS = ["all", "ft_train", "ft_val", "kooks_1_val", "heldout_v2"]
YAMLS = {
    "data_ft": ("ft_train", "ft_val", "학습용: kooks_2 날짜 분할 (Detection D04와 같음)"),
    "data_kooks_1_val": ("kooks_1_val", "kooks_1_val", "평가 전용: 설정 선택용 kooks_1_val"),
    "data_heldout_v2": ("heldout_v2", "heldout_v2", "평가 전용: 최종 1회 heldout_v2"),
}

def parse_args():
    ap = argparse.ArgumentParser(description = "IJmond 마스크 -> YOLO Segmentation 데이터셋")
    ap.add_argument("--ijmond", default = "data/ijmond_seg/test", help = "images/, masks/가 있는 IJmond 원본 폴더")
    ap.add_argument("--lists", default = "data/ijmond_detect_eval/lists", help = "Detection 분할 목록 폴더")
    ap.add_argument("--out", default = "data/ijmond_seg_yolo", help = "만들 데이터셋 폴더")
    ap.add_argument("--min-area", type = int, default = 50, help = "이 픽셀 넓이보다 작은 연기 조각은 버림")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def place(src, dst):
    '''
        이미지는 하드 링크, 안 되면 복사
    '''
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)

def main():
    a = parse_args()
    import cv2
    src, lists, out = resolve(a.ijmond), resolve(a.lists), resolve(a.out)
    if (out / "labels").exists():
        sys.exit(f"[중단] 이미 있음: {out / 'labels'}  (다시 만들려면 직접 옮기거나 지운 뒤 실행)")
    (out / "images" / "all").mkdir(parents = True, exist_ok = True)
    (out / "labels" / "all").mkdir(parents = True, exist_ok = True)
    (out / "lists").mkdir(exist_ok = True)

    # 이미지마다 라벨 파일
    names = [Path(l.strip()).name for l in open(lists / "all.txt", encoding = "utf-8") if l.strip()]
    n_poly, n_empty = 0, 0
    for name in names:
        img = src / "images" / name
        mask = cv2.imread(str(src / "masks" / (Path(name).stem + ".png")))
        h, w = mask.shape[:2]
        polys = mask_to_polygons(binarize(mask), min_area = a.min_area)
        lines = [polygon_line(p, w, h) for p in polys]
        (out / "labels" / "all" / (Path(name).stem + ".txt")).write_text("\n".join(lines), encoding = "utf-8")
        place(img, out / "images" / "all" / name)
        n_poly += len(lines)
        n_empty += not lines     

    # 분할 목록을 새 경로로 다시 씀
    for lst in LISTS:
        rows = [Path(l.strip()).name for l in open(lists / f"{lst}.txt", encoding = "utf-8") if l.strip()]
        paths = [(out / "images" / "all" / n).as_posix() for n in rows]
        (out / "lists" / f"{lst}.txt").write_text("\n".join(paths) + "\n", encoding = "utf-8")
        print(f"목록 {lst}: {len(paths)}장")

    # data yaml
    for yname, (tr, va, desc) in YAMLS.items():
        text = (f"# {desc}\npath: {out.as_posix()}\ntrain: lists/{tr}.txt\nval: lists/{va}.txt\n"
                f"names:\n  0: smoke\n")
        (out / f"{yname}.yaml").write_text(text, encoding = "utf-8")
    print(f"이미지 {len(names)}장, 폴리곤 {n_poly}개, 빈 라벨 {n_empty}장")
    print("저장:", out)

if __name__ == "__main__":
    main()