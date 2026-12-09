'''
- IJmond 낮은 IoU 검수 시트 (T043): IoU가 기준보다 낮은 크롭마다 [원본 | 정답 | SAM 2] 세 칸을 나란히 그려 페이지로 모으고,
  원인 기록용 low_iou_list.csv(cause 빈 칸)를 함께 만든다
- 딥러닝에서 왜 필요한가: IJmond 정답도 사람이 SAM으로 그린 것이고 일부 연기는 라벨이 빠져 있음.
  IoU가 낮을 때 "SAM 2가 틀렸는지, 정답이 빠졌는지, 원래 경계가 애매한지"를 눈으로 나눠야 숫자를 바르게 읽을 수 있다
'''
import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.ijmond import bbox_of
from src.review_sheet import paginate
from src.steam_fp import expand

CELL = 320              # 칸 하나의 크기 (정사각형)
PER_PAGE = 8            # 한 페이지에 8개 (2열 x 4행, 샘플마다 세 칸)
LIST_COLUMNS = ["no", "file", "camera", "iou", "low_opacity_share", "cause", "note"]

def parse_args():
    ap = argparse.ArgumentParser(description = "IJmond 낮은 IoU 검수 시트 만들기")
    ap.add_argument("--ijmond", default = "data/ijmond_seg/test/cropped", help = "images/, masks/가 있는 IJmond 크롭 폴더")
    ap.add_argument("--result", default = "data/sam2_ijmond", help = "masks/와 iou_ijmond.csv가 있는 폴더")
    ap.add_argument("--below", type = float, default = 0.7, help = "이 IoU 미만만 시트에 넣음 (판단 기준의 go 경계)")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def fit(img, size = CELL):
    '''긴 쪽을 size에 맞추고(비율 유지) 검은 정사각형 칸에 넣음'''
    import cv2
    import numpy as np
    s = size / max(img.shape[:2])
    img = cv2.resize(img, (max(1, int(img.shape[1] * s)), max(1, int(img.shape[0] * s))))
    cell = np.zeros((size, size, 3), dtype = np.uint8)
    cell[:img.shape[0], :img.shape[1]] = img
    return cell

def tile(img, gt, pred, no):
    '''샘플 하나: 원본 | 정답(짙은 연기 초록, 옅은 연기 노랑) | SAM 2(빨강), 세 칸 모두 같은 영역을 확대'''
    import cv2
    import numpy as np
    h, w = img.shape[:2]
    g = gt[..., 0] if gt.ndim == 3 else gt
    box = bbox_of((g > 0) | pred)                                       # 정답과 SAM 2를 모두 감싸는 영역
    x1, y1, x2, y2 = expand(box, w, h, 1.5)
    if x2 - x1 < 64 or y2 - y1 < 64:                                    # 아주 작은 연기는 최소 64픽셀은 보이게
        x1, y1, x2, y2 = expand(box, w, h, max(1.5, 64 / max(1, min(box[2] - box[0], box[3] - box[1]))))
    raw = img[y1:y2, x1:x2]
    g, p = g[y1:y2, x1:x2], pred[y1:y2, x1:x2]

    def paint(sel):
        out = raw.copy()
        for m, c in sel:
            out[m] = (0.5 * out[m] + 0.5 * np.array(c)).astype(np.uint8)  # 반투명으로 칠함
        return out

    gt_view = paint([(g == 255, (0, 255, 0)), (g == 155, (0, 255, 255))])
    sam_view = paint([(p, (0, 0, 255))])
    trio = np.hstack([fit(raw), fit(gt_view), fit(sam_view)])
    cv2.rectangle(trio, (0, 0), (60, 28), (0, 0, 0), -1)
    cv2.putText(trio, str(no), (4, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
    return trio

def main():
    a = parse_args()
    import cv2
    import numpy as np
    src, res = resolve(a.ijmond), resolve(a.result)
    out = res / "review"
    list_csv = out / "low_iou_list.csv"
    if list_csv.exists():                                               # 검수 기록을 덮어쓰지 않음
        sys.exit(f"[중단] 이미 있음: {list_csv}  (다시 만들려면 직접 옮기거나 지운 뒤 실행)")
    with open(res / "iou_ijmond.csv", encoding = "utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if float(r["iou"]) < a.below]
    rows.sort(key = lambda r: float(r["iou"]))                          # 가장 낮은 것부터
    out.mkdir(parents = True, exist_ok = True)

    tiles, listing = [], []
    for no, r in enumerate(rows, start = 1):
        name = r["file"]
        img = cv2.imread(str(src / "images" / (Path(name).stem + ".jpg")))
        gt = cv2.imread(str(src / "masks" / name))
        pred = cv2.imread(str(res / "masks" / name), cv2.IMREAD_GRAYSCALE) > 0
        tiles.append(tile(img, gt, pred, no))
        listing.append({"no": no, "file": name, "camera": r["camera"], "iou": r["iou"],
                        "low_opacity_share": r["low_opacity_share"], "cause": "", "note": ""})

    for pg, page in enumerate(paginate(tiles, PER_PAGE), start = 1):
        sheet = np.zeros((4 * CELL, 2 * 3 * CELL, 3), dtype = np.uint8)   # 4행 x (샘플 2개 x 칸 3개)
        for i, t in enumerate(page):
            rr, cc = divmod(i, 2)
            sheet[rr * CELL:(rr + 1) * CELL, cc * 3 * CELL:(cc + 1) * 3 * CELL] = t
        cv2.imwrite(str(out / f"low_iou_{pg:02d}.jpg"), sheet)
    with open(list_csv, "w", newline = "", encoding = "utf-8-sig") as f:
        wr = csv.DictWriter(f, fieldnames = LIST_COLUMNS)
        wr.writeheader()
        wr.writerows(listing)
    print(f"IoU {a.below} 미만 {len(listing)}장, 시트 {pg}장 -> 시트의 번호 = low_iou_list.csv의 no")
    print("저장:", out)

if __name__ == "__main__":
    main()