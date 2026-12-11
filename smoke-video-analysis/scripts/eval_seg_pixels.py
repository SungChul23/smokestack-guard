'''
- Segmentation 픽셀 기준 평가 (spec 104 메모 6절 "픽셀 기준"): 덩어리를 만들지 않고 칠한 곳 합집합으로 잼
- 라이브 작업자와 같은 방식: 연기 면적 %로 판단, 0.01% 이상 칠하면 "칠함"
- 연기 이미지 목록(--list): 픽셀 IoU·Dice·P/R, 이미지 재현율, 이미지당 시간
- 연기 없는 이미지 목록(--bg): 오경보 비율
'''
import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.pixel_eval import false_alarm, pixel_stats
from src.unet_seg import label_to_semantic

EVAL_W, EVAL_H = 480, 270       # eval_seg_masks.py와 같은 평가 해상도

def parse_args():
    ap = argparse.ArgumentParser(description = "Segmentation 픽셀 기준 평가 (S07 vs U-Net)")
    ap.add_argument("--mode", required = True, choices = ["seg", "unet"])
    ap.add_argument("--model", required = True, help = "seg: YOLO seg 가중치, unet: U-Net 가중치")
    ap.add_argument("--conf", type = float, default = 0.30, help = "seg: 덩어리 신뢰도 (라이브 운영값 0.30)")
    ap.add_argument("--unet-thr", type = float, default = 0.5, help = "unet: 픽셀 확률 임계값 (라이브 설정값 0.5)")
    ap.add_argument("--list", default = "data/ijmond_seg_yolo/lists/heldout_v2.txt", help = "연기 이미지 목록 (정답 라벨 있음)")
    ap.add_argument("--bg", default = "data/ijmond_detect_eval/lists/bg_dfire_test.txt", help = "연기 없는 이미지 목록. 빈 값이면 건너뜀")
    ap.add_argument("--thr-area", type = float, default = 0.01, help = "칠했다고 보는 최소 면적 % (라이브 thr_on)")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def label_path(img_path):
    p = Path(img_path)
    return p.parents[2] / "labels" / p.parent.name / (p.stem + ".txt")

def make_predict(a):
    '''
        "이미지 -> (EVAL_H, EVAL_W) 칠한 곳 합집합" 함수
    '''
    if a.mode == "unet":
        from src.unet_infer import load_unet, predict_prob
        unet = load_unet(str(resolve(a.model)))
        return lambda img: predict_prob(unet, img, EVAL_W, EVAL_H) > a.unet_thr

    from ultralytics import YOLO
    from ultralytics.utils.ops import scale_masks
    yolo = YOLO(str(resolve(a.model)))
    def seg(img):
        r = yolo.predict(img, imgsz = 640, conf = a.conf, verbose = False)[0]
        if r.masks is None:
            return np.zeros((EVAL_H, EVAL_W), dtype = bool)
        return (scale_masks(r.masks.data[None], (EVAL_H, EVAL_W))[0] > 0.5).any(0).cpu().numpy()
    return seg

def main():
    a = parse_args()
    predict = make_predict(a)
    images = resolve(a.list).read_text(encoding = "utf-8").split()
    predict(cv2.imread(images[0]))                          # 느린 첫 추론을 시간에서 뺌

    preds, gts, secs = [], [], []
    for p in images:
        img = cv2.imread(p)
        t0 = time.time()
        preds.append(predict(img))
        secs.append(time.time() - t0)
        lp = label_path(p)
        lines = lp.read_text(encoding = "utf-8").splitlines() if lp.exists() else []
        gts.append(label_to_semantic(lines, w = EVAL_W, h = EVAL_H).astype(bool))
    s = pixel_stats(preds, gts, thr_area = a.thr_area)

    setting = f"conf {a.conf}" if a.mode == "seg" else f"확률 > {a.unet_thr}"
    print(f"[{a.mode}] {a.model} ({setting})")
    print(f"{Path(a.list).name}: {len(images)}장 (연기 {s['n_smoke']}장)")
    print(f"  전체 픽셀 IoU {s['iou']:.3f}  Dice {s['dice']:.3f}  픽셀 P {s['p']:.3f}  R {s['r']:.3f}")
    print(f"  이미지 재현율 {s['img_recall']:.3f}  이미지 평균 IoU {s['img_mean_iou']:.3f}  이미지당 {np.mean(secs):.3f}초")

    if a.bg:
        bg = resolve(a.bg).read_text(encoding = "utf-8").split()
        fa = false_alarm([predict(cv2.imread(p)) for p in bg], thr_area = a.thr_area)
        print(f"{Path(a.bg).name}: {len(bg)}장 오경보 {fa * 100:.2f}% (면적 {a.thr_area}% 이상)")

if __name__ == "__main__":
    main()