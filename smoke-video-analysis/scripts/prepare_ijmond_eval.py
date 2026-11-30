'''
- IJmond를 Detection 평가 전용 YOLO 형식으로 변환
'''
import argparse
import csv
import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.ijmond_eval import boxes_by_image, camera_of, clip_box, merge_boxes, to_yolo

# 평가 묶음 이름 -> 포함할 카메라
GROUPS = {
    "all": None,
    "kooks_2": ("kooks_2", ),
    "kooks_1": ("kooks_1"),
    "hoogovens_6_7": ("hoogovens_6_7"),
    "heldout": ("kooks_1", "hoogovens_6_7")
}

# COCO 라벨을 이미지별 YOLO 라벨 정보로 바꿈
def convert(coco):
    size = {i["file_name"]: (i["width"], i["height"]) for i in coco["images"]}                      # 파일명 -> (가로, 세로)
    rows = []
    for name, raw in boxes_by_image(coco).items():                                                                    # 이미지별 원래 박스
        w, h = size[name]
        merged = merge_boxes(raw)                                                                        # 겹치는 박스 합치기
        kept = [c for c in (clip_box(b, w, h) for b in merged) if c is not None]     # 이미지 밖은 자르고 넓이가 없는 박스는 버림
        rows.append({"name": name, "camera": camera_of(name), "w": w, "h": h,
                    "n_raw": len(raw), "n_merged": len(merged), "n_kept": len(kept),
                    "yolo": [to_yolo(b, w, h) for b in kept]})                                                         # 학습 도구가 읽는 정규화 값
    return rows

# 이미지 한 장과 라벨을 평가용 폴더에 생성
def write_item(row, src_dir, out, link):
    img_src = src_dir / row["name"]                                                                 # 원본 이미지
    img_dst = out / "images" / "all" / row["name"]                                                  # 이미지 저장 위치
    lab_dst = out / "labels" / "all" / (Path(row["name"]).stem + ".txt")                            # 라벨 저장 위치
    img_dst.parent.mkdir(parents = True, exist_ok = True)   
    lab_dst.parent.mkdir(parents = True, exist_ok = True)
    if not img_dst.exists():                                                                             # 이미 있다면 다시 만들지 않음
        if link:
            os.link(img_src, img_dst)                                                                    # 하드 링크: 복사 없이 같은 파일을 가리킴
        else:
            shutil.copy2(img_src, img_dst)                                                               
    lines = [f"0 {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}" for cx, cy, bw, bh in row["yolo"]]      # 클래스는 smoke 하나 (0)
    lab_dst.write_text("\n".join(lines) + ("\n" if lines else ""), encoding = "utf-8")                   # 연기 없는 이미지는 빈 파일

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required = True, help = "IJmond test 폴더")
    ap.add_argument("--out", required = True, help = "평가용 폴더 생성 위치")
    ap.add_argument("--link", action = "store_true", help = "이미지를 복사하지 않고 하드 링크")
    ap.add_argument("--dry-run", action = "store_true", help = "파일을 쓰지 않고 개수만 출력")
    a = ap.parse_args()
    root, out = Path(a.root), Path(a.out)
    src_dir = root / "images"

    coco = json.loads((root / "_annotations.coco.json").read_text(encoding = "utf-8"))
    rows = convert(coco)
    missing = [r["name"] for r in rows if not (src_dir / r["name"]).exists()]
    if missing:
        sys.exit(f"[중단] 이미지가 없다 {len(missing)}장 (예: {missing[0]})")

    cam = Counter(r["camera"] for r in rows)
    print(f"이미지 {len(rows)}장 (카메라별 {dict(cam)})")
    print(f"연기 없는 이미지 {sum(r['n_kept'] == 0 for r in rows)}장")
    print(f"박스 원래 {sum(r['n_raw'] for r in rows)}개 -> 겹치는 이미지 합친 뒤 {sum(r['n_merged'] for r in rows)}개 -> 최종 {sum(r['n_kept'] for r in rows)} 개")
    if a.dry_run:
        print("dry-run: 파일을 쓰지 않았다")
        return

    for r in rows:
        write_item(r, src_dir, out, a.link)

    (out / "lists").mkdir(exist_ok = True)
    for g, cams in GROUPS.items():
        names = sorted(r["name"] for r in rows if cams is None or r["camera"] in cams)
        lst = [(out / "images" / "all" / n).resolve().as_posix() for n in names]
        (out / "lists" / f"{g}.txt").write_text("\n".join(lst) + "\n", encoding = "utf-8")
        (out / f"data_{g}.yaml").write_text(
            f"# 평가 전용: train은 도구가 요구하는 자리표시일 뿐 이 데이터로 학습하지 않는다\n"
            f"path: {out.resolve().as_posix()}\ntrain: lists/{g}.txt\nval: lists/{g}.txt\nnames:\n 0: smoke\n", encoding = "utf-8"
        )
        print(f"  {g}: {len(names)}장")

    with open(out / "eval_manifest.csv", "w", newline = "", encoding = "utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["name", "camera", "width", "height", "boxes_raw", "boxes_merged", "boxes_kept"])
        for r in rows:
            w.writerow([r["name"], r["camera"], r["w"], r["h"], r["n_raw"], r["n_merged"], r["n_kept"]])
        print("저장: ", out.resolve())

if __name__ == "__main__":
    main()
    