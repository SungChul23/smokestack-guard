'''
- D-Fire 샘플의 연기 박스마다 SAM 2로 마스크 한 장을 만들고, 품질 지표를 masks_info.csv에 기록
- D-Fire는 박스 라벨만 있기 떄문에 segmentation 학습에 바로 사용 불가
- SAM 2에 박스를 주면 그 안의 물체 윤곽을 그려줌. 이 마스크가 쓸 만한지 100장으로 확인
'''
import argparse
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.boxes import area_ratio, to_pixel, fire_points
from src.labels import read_label
from src.maskstats import mask_area_ratio, mask_to_box_ratio, n_components
from src.schema import MASKS_INFO

SMOKE = 0
FIRE = 1

def parse_args():
    ap = argparse.ArgumentParser(description = "SAM 2 박스 프롬프트로 연기 마스크 만들기")
    ap.add_argument("--sample", default = "data/dfire_sam_sample", help = "images/, labels/, sample_list.csv가 있는 폴더")
    ap.add_argument("--out", default = "data/sam2_out", help = "마스크 PNG와 masks_info.csv를 둘 폴더")
    ap.add_argument("--config", default = "configs/sam2.1/sam2.1_hiera_t.yaml", help = "SAM 2 설정 (sam2 패키지 안의 경로)")
    ap.add_argument("--checkpoint", default = "weights/sam2.1_hiera_tiny.pt", help = "SAM 2 가중치")
    ap.add_argument("--device", default = "cuda", help = "cuda 또는 cpu")
    ap.add_argument("--limit", type = int, default = None, help = "앞에서부터 이 장수만 처리 (동작 확인용)")
    ap.add_argument("--list", default = "sample_list.csv", help = "처리할 이미지 목록 csv")
    ap.add_argument("--neg-fire", action = "store_true", help = "연기 박스와 겹치는 불꽃 박스를 '아님' 점으로 함께 줌")
    ap.add_argument("--split", default = None, help = "images/<split>, labels/<split> 구조일때 (ex: train). 연기 박스가 있는 이미지 전부 처리")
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

    sample, out = resolve(a.sample), resolve(a.out)
    info_csv = out / "masks_info.csv"
    if info_csv.exists():
        sys.exit(f"[중단] 이미 있음: {info_csv} (다시 하려면 직접 옮기거나 지운 뒤 실행)")
    img_dir = sample / "images" / a.split if a.split else sample / "images"
    lbl_dir = sample / "labels" / a.split if a.split else sample / "labels"
    if a.split:
        files = [p.name for p in sorted(img_dir.glob("*.jpg")) if any(b[0] == SMOKE for b in read_label(lbl_dir / (p.stem + ".txt")))]
    else:
        with open(sample / a.list, encoding = "utf-8-sig") as f:
            files = [r["file"] for r in csv.DictReader(f)]
        files = [n for n in files if (lbl_dir / (Path(n).stem + ".txt")).exists()
                 and any(b[0] == SMOKE for b in read_label(lbl_dir / (Path(n).stem + ".txt")))]
        
    if a.limit:
        files = files[:a.limit]
    (out / "masks").mkdir(parents = True, exist_ok = True)

    model_name = Path(a.checkpoint).stem + ("+negfire" if a.neg_fire else "")
    predictor = SAM2ImagePredictor(build_sam2(a.config, str(resolve(a.checkpoint)), device = a.device))
    if a.device == "cuda":
        torch.cuda.reset_peak_memory_stats()

    rows, t_start, n_neg = [], time.time(), 0
    for i, name in enumerate(files, start = 1):
        bgr = cv2.imread(str(img_dir / name))
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        labels = read_label(lbl_dir / (Path(name).stem + ".txt"))
        smoke = [b[1:] for b in labels if b[0] == SMOKE]
        fires = [to_pixel(b[1:], w, h) for b in labels if b[0] == FIRE] if a.neg_fire else []
        t0 = time.time()
        with torch.inference_mode(), torch.autocast(a.device, dtype = torch.bfloat16, enabled = a.device == "cuda"):
            predictor.set_image(rgb)
            for idx, box in enumerate(smoke):
                px = to_pixel(box, w, h)
                if px is None:
                    continue
                pts = fire_points(px, fires)
                coords = np.array(pts, dtype = np.float32) if pts else None
                point_labels = np.zeros(len(pts), dtype = np.int32) if pts else None
                n_neg += bool(pts)
                masks, scores, _ = predictor.predict(point_coords = coords, point_labels = point_labels, box = np.array(px, dtype = np.float32)[None, :], multimask_output = False)
                mask = (masks[0] > 0).astype(np.uint8) * 255
                mask_file = f"{Path(name).stem}_box{idx}.png"
                cv2.imwrite(str(out / "masks" / mask_file), mask)
                rows.append({"file": name, "box_idx": idx, "mask_file": mask_file,
                             "box_area_ratio": round(area_ratio(px, w, h), 6),
                             "mask_area_ratio": round(mask_area_ratio(mask), 6),
                             "mask_to_box_ratio": round(mask_to_box_ratio(mask, px) ,4),
                             "score": round(float(scores[0]), 4),
                             "n_components": n_components(mask),
                             "model": model_name, 
                             "elapsed_s": None})
            n_new = sum(1 for r in rows if r["file"] == name)
            for r in rows[len(rows) - n_new:]:
                r["elapsed_s"] = round((time.time() - t0) / max(1, n_new), 3)
            if i % 500 == 0 or i == len(files):
                with open(info_csv, "w", newline = "", encoding = "utf-8-sig") as f:
                    wr = csv.DictWriter(f, fieldnames = MASKS_INFO)
                    wr.writeheader()
                    wr.writerows(rows)
        total = time.time() - t_start                                                       # 요약은 반복이 끝난 뒤 한 번만
    print(f"이미지 {len(files)}장, 마스크 {len(rows)}개, 총 {total:.1f}초 (박스당 {total / max(1, len(rows)):.2f}초)")
    print(f"불꽃 점을 받은 박스: {n_neg}개")
    if a.device == "cuda":
        print(f"GPU 메모리 최대 {torch.cuda.max_memory_allocated() / 2**20:.0f} MB")
    print("저장:", out / "masks", "/", info_csv)

if __name__ == "__main__":
    main()
