'''
- Label Studio 내보내기 Json을 YOLO 상자 라벨과 학습, 검증 목록으로 바꿈
'''
import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.ls_export import task_file, latest_annotation, rect_to_yolo, task_status

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("export", help = "Label Studio에서 내보낸 JSON 파일")
    ap.add_argument("--label-dir", default = "data/frissewind/label", help = "images/와 selection.csv가 있는 폴더")
    ap.add_argument("--dry-run", action = "store_true", help = "파일을 쓰지 않고 개수만 출력")
    a = ap.parse_args()
    root = Path(a.label_dir)

    with open(root / "selection.csv", encoding = "utf-8-sig") as f:
        sel = {r["file"]: r for r in csv.DictReader(f)}
    tasks = json.loads(Path(a.export).read_text(encoding = "utf-8"))

    labels, lists, count = {}, {"train": [], "val": []}, Counter()
    for t in tasks:
        name = task_file(t)
        if name not in sel:
            sys.exit(f"[중단] selection.csv에 없는 이미지: {name}")
        ann = latest_annotation(t)
        status = task_status(ann["result"]) if ann else "unlabeled"
        split = sel[name]["split"]
        count[(sel[name]["cam"], split, status)]  += 1
        if status in ("exclude", "unlabeled"):
            continue
        boxes = [rect_to_yolo(r["value"]) for r in ann["result"] if r["type"] == "rectanglelabels"]
        labels[name] = "".join(f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}\n" for cx, cy ,w, h in boxes if w > 0 and h > 0)
        lists[split].append((root / "images" / name).resolve().as_posix())

    for k in sorted(count):
        print(*k, count[k])
    for split, paths in lists.items():
        print(f"{split}: {len(paths)}장")
    missing = set(sel) - {task_file(t) for t in tasks}
    if missing:
        print(f"[주의] 내보내기에 없는 이미지 {len(missing)}장 (예: {sorted(missing)[0]})")
    if a.dry_run:
        print("dry-run: 파일을 쓰지 않았다")
        return

    (root / "labels").mkdir(exist_ok = True)
    for name, text in labels.items():
        (root / "labels" / (Path(name).stem + ".txt")).write_text(text, encoding = "utf-8")     # 음성은 빈 파일
    (root / "lists").mkdir(exist_ok = True)
    for split, paths in lists.items():
        (root / "lists" / f"fw_{split}.txt").write_text("\n".join(sorted(paths)) + "\n", encoding = "utf-8")
    print("저장:", (root / "labels").resolve(), (root / "lists").resolve())

if __name__ == "__main__":
    main()