'''
- SAM 2 마스크 검수 시트: 박스마다 [원본 주변 | 마스크를 겹친 주변] 두 칸을 나란히 그려 페이지로 모으고, 검수 기록용 review.csv를 함께 만듦
- 마스크 품질 지표는 "이상한 것"만 알려줄 뿐, 연기 윤곽을 제대로 따라가는지 사람이 원본과 나란히 봐야 판단 가능
'''
import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.bins import bin_of
from src.boxes import to_pixel
from src.labels import read_label
from src.review_sheet import paginate
from src.schema import REVIEW
from src.steam_fp import expand

CELL = 320          # 칸 하나의 크기
PER_PAGE = 8        # 한 페이지에 박스 8개

def parse_args():
    ap = argparse.ArgumentParser(description = "SAM 2 마스크 검수 시트 만들기")
    ap.add_argument("--sample", default = "data/dfire_sam_sample", help = "images/가 있는 샘플 폴더")
    ap.add_argument("--masks", default = "data/sam2_out", help = "masks/와 masks_info.csv가 있는 폴더")
    ap.add_argument("--out", default = "data/sam2_out/review", help = "시트와 review.csv를 둘 폴더")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def fit(img, size = CELL):
    '''
        긴 쪽을 size에 맞추고 점은 정사각형 안에 넣음
    '''
    import cv2
    import numpy as np
    s = size / max(img.shape[:2])
    img = cv2.resize(img, (max(1, int(img.shape[1] * s)), max(1, int(img.shape[0] * s))))
    cell = np.zeros((size, size, 3), dtype = np.uint8)
    cell[:img.shape[0], :img.shape[1]] = img
    return cell

def tile(img, mask, box, no):
    '''
        박스 하나: 왼쪽은 원본 주변(박스 초록), 오른쪽은 마스크를 빨갛게 겹친 주변
    '''
    import cv2
    import numpy as np
    h, w = img.shape[:2]
    x1, y1, x2, y2 = expand(box, w, h, 2.0)
    if x2 - x1 < 64 or y2 - y1 < 2.0:
        x1, y1, x2, y2 = expand(box, w, h, max(2.0, 64 / max(1, min(box[2] - box[0], box[3] - box[1]))))
    raw = img[y1:y2, x1:x2].copy()
    over = raw.copy()
    m = mask[y1:y2, x1:x2] > 0
    over[m] = (0.5 * over[m] + 0.5 * np.array([0, 0, 255])).astype(np.uint8)
    p0, p1 = (int(box[0]) - x1, int(box[1]) - y1), (int(box[2]) - x1, int(box[3]) - y1)
    cv2.rectangle(raw, p0, p1, (0, 255, 0), 1)
    cv2.rectangle(over, p0, p1, (0, 255, 0), 1)
    pair = np.hstack([fit(raw), fit(over)])
    cv2.rectangle(pair, (0, 0), (60, 28), (0, 0, 0), -1)
    cv2.putText(pair, str(no), (4, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
    return pair

def main():
    a = parse_args()
    import cv2
    import numpy as np
    sample, masks, out = resolve(a.sample), resolve(a.masks), resolve(a.out)
    review_csv = out / "review.csv"
    if review_csv.exists():                                             # 검수 기록을 덮어쓰지 않음
        sys.exit(f"[중단] 이미 있음: {review_csv}  (다시 만들려면 직접 옮기거나 지운 뒤 실행)")
    with open(masks / "masks_info.csv", encoding = "utf-8-sig") as f:
        infos = list(csv.DictReader(f))
    out.mkdir(parents = True, exist_ok = True)

    tiles, rows, cache = [], [], {}
    for no, r in enumerate(infos, start = 1):                           # no = review.csv의 행 번호(헤더 제외)
        if r["file"] not in cache:
            cache = {r["file"]: cv2.imread(str(sample / "images" / r["file"]))}   # 같은 이미지의 박스가 이어지므로 한 장만 보관
        img = cache[r["file"]]
        h, w = img.shape[:2]
        mask = cv2.imread(str(masks / "masks" / r["mask_file"]), cv2.IMREAD_GRAYSCALE)
        # 박스 좌표는 masks_info에 없으므로 라벨에서 다시 읽음 (box_idx = 연기 박스끼리의 순번)
        smoke = [b[1:] for b in read_label(sample / "labels" / (Path(r["file"]).stem + ".txt")) if b[0] == 0]
        box = to_pixel(smoke[int(r["box_idx"])], w, h)
        tiles.append(tile(img, mask, box, no))
        rows.append({"file": r["file"], "box_idx": r["box_idx"], "verdict": "", "fail_type": "", "steam": "",
                     "bin": bin_of(float(r["box_area_ratio"])), "note": ""})

    for p, page in enumerate(paginate(tiles, PER_PAGE), start = 1):
        sheet = np.zeros((4 * CELL, 2 * 2 * CELL, 3), dtype = np.uint8)   # 4행 x (박스 2개 x 칸 2개)
        for i, t in enumerate(page):
            rr, cc = divmod(i, 2)
            sheet[rr * CELL:(rr + 1) * CELL, cc * 2 * CELL:(cc + 1) * 2 * CELL] = t
        cv2.imwrite(str(out / f"review_{p:02d}.jpg"), sheet)
    with open(review_csv, "w", newline = "", encoding = "utf-8-sig") as f:
        wr = csv.DictWriter(f, fieldnames = REVIEW)                    # 열 순서는 계약(schema.py)과 같게
        wr.writeheader()
        wr.writerows(rows)
    print(f"박스 {len(rows)}개, 시트 {p}장 -> 시트의 번호 = review.csv의 행 번호(헤더 제외)")
    print("저장:", out)

if __name__ == "__main__":
    main()