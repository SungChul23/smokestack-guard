'''
- SAM 2와 IJmond 정답 마스크의 일치도: 카메라를 섞어 뽑은 연기 크롭마다 정답의 외접 박스로 SAM 2 마스크를 만듦
- 정답과의 IoU를 iou_ijmond.csv에 기록, 카메라별 평균, 중앙값 출력
'''
import argparse
import csv
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.ijmond import bbox_of, binarize, low_opacity_share, pick_crops
from src.ijmond_eval import camera_of
from src.metrics import mask_iou
from src.schema import IOU_IJMOND

MIN_SMOKE_PX = 100

def parse_args():
    ap = argparse.ArgumentParser(description = "SAM 2 마스크와 IJmond 정답의 IoU")
    ap.add_argument("--ijmond", default = "data/ijmond_seg/test/cropped", help = "images/, masks/가 있는 IJmond 크롭 폴더")
    ap.add_argument("--out", default = "data/sam2_ijmond", help = "마스크 PNG와 iou_ijmond.csv를 둘 폴더")
    ap.add_argument("--cap", type = int, default = 70, help = "카메라마다 최대 장수")
    ap.add_argument("--seed", type = int, default = 0)
    ap.add_argument("--config", default = "configs/sam2.1/sam2.1_hiera_t.yaml", help = "SAM 2 설정 (sam2 패키지 안의 경로)")
    ap.add_argument("--checkpoint", default = "weights/sam2.1_hiera_tiny.pt", help = "SAM 2 가중치")
    ap.add_argument("--device", default = "cuda", help = "cuda 또는 cpu")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def main():
    a = parse_args()
    import cv2
    import numpy as np
    import torch
    from sam2.build_sam import build_sam2
    from sam2.sam2_image_predictor import SAM2ImagePredictor

    src, out = resolve(a.ijmond), resolve(a.out)
    out_csv = out / "iou_ijmond.csv"
    if out_csv.exists():
        sys.exit(f"[중단] 이미 있음: {out_csv} (다시 하려면 직접 옮기거나 지운 뒤 실행)")

    # 연기가 충분히 있는 크롭만 고르고, 원본마다 한 장. 카메라마다 cap장
    smoke = [p.name for p in sorted((src / "masks").glob("*.png")) if binarize(cv2.imread(str(p))).sum() >= MIN_SMOKE_PX]
    names = pick_crops(smoke, a.cap, a.seed)
    print(f"연기 있는 크롭 {len(smoke)}장 -> 샘플 {len(names)}장")
    (out / "masks").mkdir(parents = True, exist_ok = True)

    predictor = SAM2ImagePredictor(build_sam2(a.config, str(resolve(a.checkpoint)), device = a.device))
    rows, t0 = [], time.time()
    for name in names:
        gt = cv2.imread(str(src / "masks" / name))
        img = cv2.imread(str(src / "images" / (Path(name).stem + ".jpg")))
        gt_bin = binarize(gt)
        box = bbox_of(gt_bin)
        with torch.inference_mode(), torch.autocast(a.device, dtype = torch.bfloat16, enabled = a.device == "cuda"):
            predictor.set_image(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
            masks, _, _ = predictor.predict(point_coords = None, point_labels = None, box = np.array(box, dtype = np.float32)[None, :], multimask_output = False)
            pred = masks[0] > 0
            cv2.imwrite(str(out / "masks" / name), pred.astype(np.uint8) * 255)
            rows.append({"file": name, "camera": camera_of(name),
                    "iou": round(mask_iou(pred, gt_bin), 4),
                    "low_opacity_share": round(low_opacity_share(gt), 4),
                    "box_source": "gt_bbox_all",
                    "cause": ""}) 

    with open(out_csv, "w", newline = "", encoding = "utf-8-sig") as f:
        wr = csv.DictWriter(f, fieldnames = IOU_IJMOND)
        wr.writeheader()
        wr.writerows(rows)

    print(f"{'카메라':<16}{'장수':>6}{'평균 IoU':>10}{'중앙값':>8}")
    for cam in sorted({r['camera'] for r in rows}) + ["all"]:
        ious = [r["iou"] for r in rows if cam == "all" or r["camera"] == cam]
        print(f"{cam:<16}{len(ious):>6}{statistics.mean(ious):>10.3f}{statistics.median(ious):>8.3f}")
    print(f"총 {time.time() - t0:.1f}초, 저장: {out_csv}")

if __name__ == "__main__":
    main()