'''
- 수증기 오경보 평가
    - 실행: 수증기 이미지에 모델을 돌려, 정답 연기와 겹치지 않는 예측을 잘라낸 시트와 candidates.csv로 만듦 
    -> 사람이 kind열에 steam / smoke / other를 적음
    - 분류한 결과를 집계해 수증기 오경보 이미지 비율을 출력
'''
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.review_sheet import camera_of, paginate
from src.steam_fp import candidates, expand, summarize

CAND_FIELDS = ["cand", "page", "file", "camera", "conf", "x1", "y1", "x2", "y2", "max_iou", "kind", "note"]

def parse_args():
    ap = argparse.ArgumentParser(description = "수증기 오경보 평가")
    ap.add_argument("--data", default = "data/ijmond_detect_eval", help = "images/all, labels/all, lists가 있는 폴더")
    ap.add_argument("--review", default = "data/ijmond_detect_eval/review/steam/steam_review.csv", help = "수증기 표시 CSV")
    ap.add_argument("--lists", nargs = "+", default = ["kooks_1.txt", "hoogovens_6_7.txt", "ft_val.txt"], help = "평가에 쓸 이미지 목록 (학습에 안 쓴 것만)")
    ap.add_argument("--weights", default = "runs/ijmond_ft_v2_neg300_640/weights/best.pt", help = "평가할 가중치 (D05)")
    ap.add_argument("--imgsz", type = int, default = 640, help = "추론 입력 크기")
    ap.add_argument("--conf", type = float, default = 0.15, help = "신뢰도 임계값 (D08)")
    ap.add_argument("--iou-max", type = float, default = 0.1, help = "정답과의 IoU가 이보다 작으면 후보")
    ap.add_argument("--device", default = "0", help = "GPU 번호 또는 cpu")
    ap.add_argument("--out", default = "data/ijmond_detect_eval/review/steam_fp", help = "후보 시트와 CSV를 둘 폴더 (사진이라 data/ 아래)")
    ap.add_argument("--summary", action = "store_true", help = "실행하지 않고 분류한 결과만 집계")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def read_gt(label_path, w, h):
    '''
        YOLO 라벨 -> 픽셀 박스(x1, y1, x2, y2) 목록
    '''
    if not label_path.exists():
        return []
    out = []
    for line in label_path.read_text(encoding = "utf-8").splitlines():
        p = line.split()
        if len(p) >= 5:
            cx, cy, bw, bh = (float(v) for v in p[1:5])
            out.append(((cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2 ) * h))
    return out

def steam_images(review_csv, allowed):
    '''
        검토 csv에서 steam = Y이고 허용 목록에 있는 이미지 이름
    '''
    with open(review_csv, encoding = "utf-8-sig") as f:
        return sorted(r["file"] for r in csv.DictReader(f)
                      if r["steam"].strip().upper() == "Y" and r["file"] in allowed)

def tile(img, box, ctx, no, size = 320):
    '''
        후보 주변(ctx)을 잘라 정사각형 칸에 맞추고, 후보 박스(빨강)와 번호를 그림
    ''' 
    import cv2
    import numpy as np
    x1, y1, x2, y2 = ctx
    crop = img[y1:y2, x1:x2].copy()
    cv2.rectangle(crop, (int(box[0]) - x1, int(box[1]) - y1), (int(box[2]) - x1, int(box[3]) - y1), (0, 0, 255) , 2)
    s = size / max(crop.shape[:2])
    crop = cv2.resize(crop, (max(1, int(crop.shape[1] * s)), max(1, int(crop.shape[0] * s))))
    cell = np.zeros((size, size, 3), dtype = np.uint8)
    cell[:crop.shape[0], :crop.shape[1]] = crop
    cv2.rectangle(cell, (0, 0), (70, 30), (0, 0, 0), -1)
    cv2.putText(cell, str(no), (5, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
    return cell

def run(a, data, out):
    import cv2
    import numpy as np
    from ultralytics import YOLO
    cand_csv = out / "candidates.csv"
    if cand_csv.exists():
        sys.exit(f"[중단] 이미 있음: {cand_csv} (다시 하려면 직접 옮기거나 지운 뒤 실행)")
    allowed = set()
    for lst in a.lists:
        allowed |= {Path(l.strip()).name for l in (data / "lists" / lst).read_text(encoding = "utf-8").splitlines() if l.strip()}
    names = steam_images(resolve(a.review), allowed)
    if not names:
        sys.exit("[중단] 평가할 수증기 이미지가 없음 (검토 csv의 steam 열과 --lists 확인)")
    out.mkdir(parents = True, exist_ok = True)

    model = YOLO(str(resolve(a.weights)))
    cands, tiles, per_image = [], [], []
    for name in names:
        img = cv2.imread(str(data / "images" / "all" / name))
        h, w = img.shape[:2]
        gts = read_gt(data / "labels" / "all" / (Path(name).stem + ".txt"), w, h)
        res = model.predict(img, imgsz = a.imgsz, conf = a.conf, device = a.device, verbose = False)[0]
        preds = list(zip([tuple(b) for b in res.boxes.xyxy.tolist()], res.boxes.conf.tolist()))
        found = candidates(preds, gts, a.iou_max)
        per_image.append({"file": name, "camera": camera_of(name), "gt": len(gts), "pred": len(preds), "cand": len(found)})
        for box, score, best in found:
            no = len(cands) + 1
            tiles.append(tile(img, box, expand(box, w, h, 3.0), no))
            cands.append({"cand": no, "page": (no - 1) // 20 + 1, "file": name, "camera": camera_of(name), 
                         "conf": round(score, 3), "x1": int(box[0]), "y1": int(box[1]), 
                         "x2": int(box[2]), "y2": int(box[3]), "max_iou": round(best, 3), "kind": "", "note": ""})
    for p, page in enumerate(paginate(tiles, 20), start = 1):
        sheet = np.zeros((4 * 320, 5 * 320, 3), dtype = np.uint8)
        for i, t in enumerate(page):
            r, c = divmod(i, 5)
            sheet[r * 320:(r + 1) * 320, c * 320:(c + 1) * 320] = t
        cv2.imwrite(str(out / f"cand_{p:03d}.jpg"), sheet)
    with open(cand_csv, "w", newline = "", encoding = "utf-8-sig") as f:
        wr = csv.DictWriter(f, fieldnames = CAND_FIELDS)
        wr.writeheader()
        wr.writerows(cands)
    with open(out / "images.csv", "w", newline = "", encoding = "utf-8-sig") as f:
        wr = csv.DictWriter(f, fieldnames = ["file", "camera", "gt", "pred", "cand"])
        wr.writeheader()
        wr.writerows(per_image)
    settings = {k: v for k, v in vars(a).items() if k not in ("summary", "device")}
    (out / "settings.json").write_text(json.dumps(settings, ensure_ascii = False, indent = 2), encoding = "utf-8")
    print(f"수증기 이미지 {len(names)}장, 후보 박스 {len(cands)}개 (후보가 있는 이미지 {sum(r['cand'] > 0 for r in per_image)}장)")
    print("저장:", out, " -> candidates.csv의 kind 열에 steam / smoke / other를 적은 뒤 --summary")

def print_summary(out):
    with open(out / "images.csv", encoding = "utf-8-sig") as f:
        n_images = sum(1 for _ in csv.DictReader(f))
    with open(out / "candidates.csv", encoding = "utf-8-sig") as f:
        s = summarize(list(csv.DictReader(f)), n_images)
    print(f"수증기 이미지 {n_images}장")
    print(f"  박스 수: {s['boxes']}  (미분류 {s['unclassified']}개)")
    print(f"  종류별 이미지 수: {s['images']}")
    print(f"  수증기 오경보 이미지 비율: {s['steam_image_rate']:.1%}  (기준 5% 이하)")

def main():
    a = parse_args()
    data, out = resolve(a.data), resolve(a.out)
    if a.summary:
        print_summary(out)
    else:
        run(a, data, out)

if __name__ == "__main__":
    main()