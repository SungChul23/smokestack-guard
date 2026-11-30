'''
- IJmond kooks_2를 파인튜닝용 학습/검증으로 나눔
- heldout (kooks_1, hoogovens_6_7)은 포함하지 않음 (평가 전용)
'''
import argparse
import csv
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.ijmond_split import day_of, split_by_day

HELDOUT = ("kooks_1", "hoogovens_6_7")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default = "data/ijmond_detect_eval", help = "prepare_ijmond_eval.py가 만든 폴더")
    ap.add_argument("--camera", default = "kooks_2", help = "파인튜닝에 쓸 카메라")
    ap.add_argument("--val-ratio", type = float, default = 0.2, help = "검증에 쓸 이미지 비율")
    ap.add_argument("--seed", type = int, default = 0, help = "분할 시드 (같으면 같은 분할)")
    ap.add_argument("--dry-run", action = "store_true", help = "파일을 쓰지 않고 개수만 출력")
    a = ap.parse_args()
    if a.camera in HELDOUT:
        sys.exit(f"[중단] {a.camera}는 평가 전용 카메라라 학습에 쓸 수 없다")
    root = Path(a.data_dir)
    manifest = root / "eval_manifest.csv"
    if not manifest.exists():
        sys.exit(f"[중단] {manifest}가 없다. 먼저 scripts/prepare_ijmond_eval.py를 실행하라")

    with open(manifest, encoding = "utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["camera"] == a.camera]       # 파인튜닝 카메라의 이미지만
    boxes = {r["name"]: int(r["boxes_kept"]) for r in rows}
    train, val = split_by_day([r["name"] for r in rows], a.val_ratio, a.seed)
    miss = [n for n in train + val if not (root / "images" / "all" / n).exists()]
    if miss:
        sys.exit(f"[중단] 이미지가 없다 {len(miss)}장 (예: {miss[0]})")

    for tag, names in (("학습", train), ("검증", val)):
        print(f"{tag}: {len(names)}장, 날짜 {len({day_of(n) for n in names})}일, 박스 {sum(boxes[n] for n in names)}개")
    if a.dry_run:
        print("dry-run: 파일을 쓰지 않았다")
        return

    lists = root / "lists"
    lists.mkdir(exist_ok = True)
    for tag, names in (("train", train), ("val", val)):
        paths = [(root / "images" / "all" / n).resolve().as_posix() for n in names]
        (lists / f"ft_{tag}.txt").write_text("\n".join(paths) + "\n", encoding = "utf-8")
    (root / "data_finetune.yaml").write_text(
        f"# 파인튜닝용: {a.camera}를 날짜 단위로 학습/검증 분할 (heldout 카메라는 포함하지 않는다)\n"
        f"path: {root.resolve().as_posix()}\ntrain: lists/ft_train.txt\nval: lists/ft_val.txt\nnames:\n 0: smoke\n", encoding = "utf-8")
    print("저장: ", root.resolve() / "data_finetune.yaml")

if __name__ == "__main__":
    main()