'''
- 파인튜닝 목록에 D-Fire의 연기 없는 이미지를 섞어 새 학습 설정을 만듬
- 목적: 오경보를 줄이기 위해 연기가 아닌 장면도(음성) 보여줌
'''
import argparse
import csv
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.negatives import sample_negatives

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default = "data/ijmond_detect_eval", help = "split_ijmond_finetune.py가 목록을 만든 폴더")
    ap.add_argument("--dfire-dir", default = "data/dfire_detect", help = "prepare_yolo_dataset.py가 만든 D-Fire 폴더")
    ap.add_argument("--n-train", type = int, default = 300, help = "학습에 섞을 연기 없는 이미지 수")
    ap.add_argument("--n-val", type = int, default = 75, help = "검증에 섞을 연기 없는 이미지 수")
    ap.add_argument("--seed", type = int, default = 0, help = "뽑기 시드")
    ap.add_argument("--name", default = "neg300", help = "결과 목록·설정 파일 이름에 붙일 표시")
    ap.add_argument("--dry-run", action = "store_true", help = "파일을 쓰지 않고 개수만 출력")
    a = ap.parse_args()
    root, dfire = Path(a.data_dir), Path(a.dfire_dir)

    with open(dfire / "split_manifest.csv", encoding = "utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    lists = {}
    for split, n in (("train", a.n_train), ("val", a.n_val)):
        base = (root / "lists" / f"ft_{split}.txt").read_text(encoding = "utf-8").split()     # 기존 kooks_2 목록
        neg = [dfire / "images" / split / f"{s}.jpg" for s in sample_negatives(rows, split, n, a.seed)]
        miss = [p for p in neg if not p.exists() or not (dfire / "labels" / split / (p.stem + ".txt")).exists()]
        if miss:
            sys.exit(f"[중단] 이미지나 라벨이 없다 {len(miss)}장 (예: {miss[0]})")
        lists[split] = base + [p.resolve().as_posix() for p in neg]
        print(f"{split}: kooks_2 {len(base)}장 + 연기 없는 D-Fire {len(neg)}장 = {len(lists[split])}장 (연기 없는 비율 {len(neg) / len(lists[split]):.0%})")
    if a.dry_run:
        print("dry-run: 파일을 쓰지 않았다")
        return

    for split, paths in lists.items():
        (root / "lists" / f"ft_{a.name}_{split}.txt").write_text("\n".join(paths) + "\n", encoding = "utf-8")
    (root / f"data_finetune_{a.name}.yaml").write_text(
        f"# 파인튜닝용: kooks_2 날짜 분할 + D-Fire 연기 없는 이미지 (학습 {a.n_train}, 검증 {a.n_val}, 시드 {a.seed}). heldout과 D-Fire test는 포함하지 않는다\n"
        f"path: {root.resolve().as_posix()}\ntrain: lists/ft_{a.name}_train.txt\nval: lists/ft_{a.name}_val.txt\nnames:\n 0: smoke\n", encoding = "utf-8")
    print("저장: ", (root / f"data_finetune_{a.name}.yaml").resolve())

if __name__ == "__main__":
    main()