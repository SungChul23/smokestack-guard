'''
- IJmond 원본 이미지에서 수증기가 보이는 이미지를 세기 위한 검토 시트를 만듦
- 기존 라벨은 초록 박스로 그려, 라벨 없는 연기도 함께 찾을 수 있게 함
'''
import argparse
import csv
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.review_sheet import camera_of, clip_of, frame_of, order, paginate, summarize

FIELDS = ["no", "page", "file", "camera", "clip", "frame", "gt_boxes", "steam", "unlabeled_smoke", "note"]

def parse_args():
    ap = argparse.ArgumentParser(description = "수증기 검토 시트 만들기 / 집계")
    ap.add_argument("--data", default = "data/ijmond_detect_eval", help = "images/all, labels/all이 있는 폴더")
    ap.add_argument("--out", default = "data/ijmond_detect_eval/review/steam", help = "페이지 이미지와 CSV를 둘 폴더")
    ap.add_argument("--cols", type = int, default = 4, help = "한 페이지의 열 수")
    ap.add_argument("--rows", type = int, default = 3, help = "한 페이지의 행 수")
    ap.add_argument("--thumb-w", type = int, default = 480, help = "썸네일 가로 픽셀")
    ap.add_argument("--summary", action = "store_true", help = "시트를 만들지 않고, 표시한 CSV를 집계만 함")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def read_boxes(label_path):
    '''
        YOLO 라벨 파일의 박스 (cx, cy, w, h)목록. 파일이 없으면 빈 목록
    '''
    if not label_path.exists():
        return []
    boxes = []
    for line in label_path.read_text(encoding = "utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 5:
            boxes.append(tuple(map(float, parts[1:5])))
    return boxes

def thumbnail(img_path, boxes, no, tw):
    '''
        라벨 박스와 번호를 그린 썸네일
    '''
    import cv2
    img = cv2.imread(str(img_path))
    h, w = img.shape[:2]
    for cx, cy, bw, bh in boxes:
        p0 = (int((cx - bw / 2) * w), int((cy - bh / 2) * h))
        p1 = (int((cx + bw / 2) * w), int((cy + bh / 2) * h))
        cv2.rectangle(img, p0, p1, (0, 255, 0), 4)

    th = int(tw * h / w)
    img = cv2.resize(img, (tw, th))
    cv2.rectangle(img, (0, 0), (90, 36), (0, 0, 0), -1)
    cv2.putText(img, str(no), (6, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
    return img

def make_sheet(a, data, out):
    import cv2
    import numpy as np
    csv_path = out / "steam_review.csv"
    if csv_path.exists():
        sys.exit(f"[중단] 이미 있음: {csv_path} (다시 만들려면 직접 만들거나 지운뒤 실행)")
    names = order([p.name for p in (data / "images" / "all").glob("*.jpg")])
    if not names:
        sys.exit(f"[중단] 이미지가 없음: {data / 'images' / 'all'}")
    out.mkdir(parents = True, exist_ok = True)

    rows, per_page = [], a.cols * a.rows
    for page_no, page in enumerate(paginate(names, per_page), start = 1):
        thumbs = []
        for name in page:
            no = len(rows) + 1
            boxes = read_boxes(data / "labels" / "all" / (Path(name).stem + ".txt"))
            thumbs.append(thumbnail(data / "images" / "all" / name, boxes, no, a.thumb_w))
            rows.append({"no": no, "page": page_no, "file": name, "camera": camera_of(name), 
                         "clip": clip_of(name), "frame": frame_of(name), "gt_boxes": len(boxes), 
                         "steam": "", "unlabeled_smoke": "", "note": ""})
        th, tw = thumbs[0].shape[:2]
        sheet =  np.zeros((th * a.rows, tw * a.cols, 3), dtype = np.uint8)
        for i, t in enumerate(thumbs):
            r, c = divmod(i, a.cols)
            sheet[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = cv2.resize(t, (tw, th))
        cv2.imwrite(str(out / f"page_{page_no:03d}.jpg"), sheet)

    with open(csv_path, "w", newline = "", encoding = "utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames = FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"이미지 {len(rows)}장, 페이지 {page_no}개")
    print("저장: ", out, "/", csv_path)

def print_summary(out):
    csv_path = out / "steam_review.csv"
    with open(csv_path, encoding = "utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for key in ("steam", "unlabeled_smoke"):
        print(f"[{key}] Y / N / ? / 안 봄")
        for cam, c in sorted(summarize(rows, key).items()):
            print(f"  {cam:15s} {c['Y']:4d} {c['N']:4d} {c['?']:4d} {c['']:4d}")

def main():
    a = parse_args()
    data, out = resolve(a.data), resolve(a.out)
    if a.summary:
        print_summary(out)
    else:
        make_sheet(a, data, out)

if __name__ == "__main__":
    main()