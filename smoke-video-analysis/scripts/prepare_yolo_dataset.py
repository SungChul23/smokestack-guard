'''
- D-Fire를 연기 단일 클래스 학습 형식으로 구성
'''
import argparse
import csv
import os
import shutil
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.detect_dataset import classify_image, exclude_fire_only, filter_smoke_labels, parse_name, smoke_ratio, split_items
from src.labels import read_label

# 한 분할의 이미지 정보를 모음
def scan(root, split):
    items = []
    for lab in sorted ((root / split / "labels").glob("*.txt")):                                        # 라벨을 이름순으로 하나씩
        img = root / split / "images" / (lab.stem + ".jpg")                                        # 짝이 되는 이미지 경로
        if not img.exists():                                                                            # 이미지가 없으면 건너뜀
            continue
        prefix , num = parse_name(lab.stem)                                                   # 파일명에서 접두어와 번호 분리
        boxes = read_label(lab)                                                                   # 박스 읽기
        items.append({"stem": lab.stem, "prefix": prefix, "num": num, "origin": split,                  
                      "kind": classify_image(boxes), "img": img, "boxes": filter_smoke_labels(boxes)})
    return items

# 이미지 한 장과 라벨을 학습용 폴더에 만듦
def write_item(item, out, subset, link):
    img_dst = out / "images" / subset / (item["stem"] + ".jpg")                     # 이미지 저장 위치
    lab_dst = out / "labels" / subset / (item["stem"] + ".txt")                     # 라벨 저장 위치
    img_dst.parent.mkdir(parents = True, exist_ok = True)                                # 폴더가 없으면 만듦
    lab_dst.parent.mkdir(parents = True, exist_ok = True)
    if not img_dst.exists():                                                             # 이미 있으면 다시 만들지 않음
        if link:
            os.link(item["img"], img_dst)                                                # 하드 링크: 복사 없이 같은 파일을 가리킴
        else:
            shutil.copy2(item["img"], img_dst)                                           # 일반 복사
    lines = [f"0 {cx} {cy} {w} {h}" for _, cx, cy, w, h in item["boxes"]]     # 연기 박스를 YOLO 형식 줄로
    lab_dst.write_text("\n".join(lines) + ("\n" if lines else ""), encoding = "utf-8")   # 박스가 없으면 빈 파일

# %로 출력
def pct(x):
    return f"{x * 100:.1f}%"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required = True, help = "D-Fire 폴더 (train/, test/ 포함)")
    ap.add_argument("--out", required = True, help = "구성 결과를 만들 폴더")
    ap.add_argument("--val-ratio", type = float, default = 0.10)                                                                # 검증 비율
    ap.add_argument("--n-blocks", type = int, default = 10)                                                                     # 검증 블록 수
    ap.add_argument("--gap", type = int, default = 5, help = "검증 블록 양옆에서 학습에서 뺄 프레임 수")
    ap.add_argument("--max-ratio-gap-pp", type = float, default = 5.0, help = "학습, 검증, 연기 이미지 비율 차이 허용치 (%%p)")
    ap.add_argument("--test-drop-fire-only", action = "store_true", help = "test에서도 불꽃만 있는 이미지를 뺀다")
    ap.add_argument("--link", action = "store_true", help = "이미지를 복사하지 않고 하드 링크")
    ap.add_argument("--dry-run", action = "store_true", help = "파일을 쓰지 않고 개수만 출력")
    a = ap.parse_args()
    root, out = Path(a.root), Path(a.out)

    train_all, test_all = scan(root, "train"), scan(root, "test")                                           # 두 분할 읽기
    train_kept = exclude_fire_only(train_all)                                                                     # train에서 불꽃만 있는 이미지 제외
    test_kept = exclude_fire_only(test_all) if a.test_drop_fire_only else test_all                                # test는 기본 유지
    train, val, dropped = split_items(train_kept, a.val_ratio, a.n_blocks, a.gap)                     # 블록 분할

    gap_pp = abs(smoke_ratio(val) - smoke_ratio(train)) * 100                                                    # 학습, 검증의 연기 이미지 비율 차이
    print(f"train 원본 {len(train_all)}장 -> 불꽃만 제외 {len(train_all) - len(train_kept)}장 -> {len(train_kept)}장")
    print(f"  학습 {len(train)}장 / 검증 {len(val)}장 / 경계 제외 {len(dropped)}장")
    print(f"  연기 이미지 비율: 학습 {pct(smoke_ratio(train))} / 검증 {pct(smoke_ratio(val))} (차이 {gap_pp:.1f}%p)")

    n_fire_test = sum(i["kind"] == "fire_only" for i in test_kept)
    print(f"test {len(test_all)}장 -> {len(test_kept)}장 (불꽃만 있는 이미지 {n_fire_test}장 포함)")
    total = len(train) + len(val) + len(test_kept)
    print(f"비율 학습:검증:test = {len(train) / total * 10:.1f} : {len(val) / total * 10:.1f} : {len(test_kept) / total * 10:.1f}")

    if gap_pp > a.max_ratio_gap_pp:                                                             # 비율 차이가 기준을 넘으면 파일을 쓰기 전에 중단
        sys.exit(f"[중단] 연기 이미지 비율 차이 {gap_pp:.1f}%p > 허용 {a.max_ratio_gap_pp}%p")   
    if a.dry_run:                                                                               # 개수만 보고 끝
        print("dry-run: 파일을 쓰지 않았다")
        return

    for subset, rows in (("train", train), ("val", val), ("test", test_kept)):                  # 실제 구성
        for r in rows:
            write_item(r, out, subset, a.link)
    (out / "data.yaml").write_text(                                                             # 학습 도구가 읽을 설정 파일
        f"path: {out.resolve().as_posix()}\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n 0: smoke\n", encoding = "utf-8"
    )
    assigned = {}                                                                         # 이미지 -> 배정 결과
    for name, rows in (("train", train), ("val", val), ("dropped_gap", dropped)):
        for r in rows:
            assigned[r["stem"]] = name
    test_stems = {r["stem"] for r in test_kept}
    with open(out / "split_manifest.csv", "w", newline = "", encoding = "utf-8-sig") as f:      # 기록: 어떤 이미지가 어디로 갔는지
        w = csv.writer(f)
        w.writerow(["stem", "origin", "prefix", "num", "kind", "assigned"])
        for r in train_all + test_all:
            state = assigned.get(r["stem"]) or ("test" if r["stem"] in test_stems else "excluded_fire_only")
            w.writerow([r["stem"], r["origin"], r["prefix"], r["num"], r["kind"], state])
    print("저장: ", out.resolve())

if __name__ == "__main__":
    main()