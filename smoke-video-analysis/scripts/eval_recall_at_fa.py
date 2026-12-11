'''
- 모델 비교안 A (spec 104 메모 7절): 같은 오경보율에서 위치가 맞는 프레임 재현율, S07 vs U01c
- 두 모델을 같은 이미지에 돌려 임계값마다 "맞음(연기 이미지)"과 "칠함(연기 없는 이미지)"을 기록
- 각 모델이 오경보율 target 이하 중 재현율이 가장 높은 임계값을 갖고, 날짜 단위 부트스트랩으로 차이의 95% 구간을 냄
- 연기 있음/없음은 라벨 파일에 상자가 있는지로 나눔 (정답 = 사람 상자)
'''
import argparse
import csv
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.pixel_eval import boxes_to_mask, date_of, label_path_of, paired_bootstrap, recall_at_fa

EVAL_W, EVAL_H = 480, 270       # 다른 Segmentation 평가와 같은 해상도
S07_THRS = np.round(np.arange(0.05, 0.901, 0.05), 2)
UNET_THRS = np.round(np.arange(0.05, 0.951, 0.05), 2)

def parse_args():
    ap = argparse.ArgumentParser(description = "같은 오경보율에서 프레임 재현율 비교 (메모 7절)")
    ap.add_argument("--lists", nargs = "+", default = ["data/frissewind/label/lists/fw_train.txt", "data/frissewind/label/lists/fw_val.txt"])
    ap.add_argument("--s07", default = "runs/ijmond_seg_s07_neg300/weights/best.pt")
    ap.add_argument("--unet", default = "runs/unet_u01c/weights/best.pt")
    ap.add_argument("--target", type = float, default = 0.02, help = "주지표의 오경보율 상한")
    ap.add_argument("--thr-area", type = float, default = 0.01, help = "칠했다고 보는 최소 면적 % (라이브 thr_on)")
    ap.add_argument("--n-boot", type = int, default = 2000)
    ap.add_argument("--out", default = "runs/eval_recall_at_fa", help = "임계값별 곡선 csv를 쓸 폴더")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def s07_masks(a):
    '''
        이미지 -> 임계값마다 칠한 곳 (임계값 수, H, W). 가장 낮은 conf로 한 번 추론하고 conf로 거름
    '''
    from ultralytics import YOLO
    from ultralytics.utils.ops import scale_masks
    yolo = YOLO(str(resolve(a.s07)))
    def run(img):
        r = yolo.predict(img, imgsz = 640, conf = float(S07_THRS[0]), verbose = False)[0]
        out = np.zeros((len(S07_THRS), EVAL_H, EVAL_W), dtype = bool)
        if r.masks is None:
            return out
        ms = (scale_masks(r.masks.data[None], (EVAL_H, EVAL_W))[0] > 0.5).cpu().numpy()
        conf = r.boxes.conf.cpu().numpy()
        for j, t in enumerate(S07_THRS):
            keep = conf >= t
            if keep.any():
                out[j] = ms[keep].any(0)
        return out
    return run

def unet_masks(a):
    from src.unet_infer import load_unet, predict_prob
    unet = load_unet(str(resolve(a.unet)))
    def run(img):
        prob = predict_prob(unet, img, EVAL_W, EVAL_H)
        return prob[None] > UNET_THRS[:, None, None]
    return run

def collect(run, images, gts, min_px):
    '''
        -> hits (연기 이미지, 임계값), fas (연기 없는 이미지, 임계값), 이미지당 시간
    '''
    run(cv2.imread(images[0]))                              # 느린 첫 추론을 시간에서 뺌
    hits, fas, secs = [], [], []
    for p, gt in zip(images, gts):
        img = cv2.imread(p)
        t0 = time.time()
        ms = run(img)
        secs.append(time.time() - t0)
        if gt.any():
            hits.append((ms & gt).sum((1, 2)) >= min_px)       # 정답 상자 안을 칠함
        else:
            fas.append(ms.sum((1, 2)) >= min_px)               # 어디든 칠함
    return np.array(hits), np.array(fas), float(np.mean(secs))

def main():
    a = parse_args()
    images = [p for l in a.lists for p in resolve(l).read_text(encoding = "utf-8").split()]
    gts = []
    for p in images:
        lp = label_path_of(p)
        lines = lp.read_text(encoding = "utf-8").splitlines() if lp.exists() else []
        gts.append(boxes_to_mask(lines, w = EVAL_W, h = EVAL_H))
    pos_g = [date_of(p) for p, g in zip(images, gts) if g.any()]
    neg_g = [date_of(p) for p, g in zip(images, gts) if not g.any()]
    min_px = int(np.ceil(a.thr_area / 100 * EVAL_W * EVAL_H))
    print(f"이미지 {len(images)}장: 연기 {len(pos_g)}장, 연기 없음 {len(neg_g)}장, 날짜 {len(set(pos_g) | set(neg_g))}개. 칠함 = {min_px}픽셀 이상")

    res = {}
    for name, make, thrs, live in [("S07", s07_masks, S07_THRS, 0.30), ("U01c", unet_masks, UNET_THRS, 0.50)]:
        hits, fas, sec = collect(make(a), images, gts, min_px)
        res[name] = (hits, fas)
        print(f"\n[{name}] 이미지당 {sec:.3f}초")
        for target in (0.01, a.target, 0.05):
            r, f, j = recall_at_fa(hits, fas, target)
            mark = "  <- 주지표" if target == a.target else ""
            at = "만족하는 임계값 없음" if j is None else f"임계값 {thrs[j]:.2f}, 오경보 {f * 100:.1f}%"
            print(f"  오경보 {target * 100:.0f}% 이하: 재현율 {r:.3f} ({at}){mark}")
        k = int(np.argmin(np.abs(thrs - live)))
        print(f"  라이브 설정값 {live:.2f}: 재현율 {hits[:, k].mean():.3f}, 오경보 {fas[:, k].mean() * 100:.1f}%")

        out = resolve(a.out)
        out.mkdir(parents = True, exist_ok = True)
        with open(out / f"curve_{name}.csv", "w", newline = "", encoding = "utf-8") as f:
            w = csv.writer(f)
            w.writerow(["thr", "recall", "false_alarm"])
            for j, t in enumerate(thrs):
                w.writerow([f"{t:.2f}", f"{hits[:, j].mean():.4f}", f"{fas[:, j].mean():.4f}"])

    point, lo, hi = paired_bootstrap(pos_g, neg_g, res["S07"], res["U01c"], a.target, n = a.n_boot, seed = 0)
    print(f"\n주지표 차이 (U01c - S07, 오경보 {a.target * 100:.0f}% 이하): {point:+.3f}  95% 구간 [{lo:+.3f}, {hi:+.3f}]")
    if lo > 0:
        verdict = "U01c 우세"
    elif lo >= -0.05 and hi <= 0.05:
        verdict = "동등"
    elif hi < 0:
        verdict = "S07 우세"
    else:
        verdict = "판단 보류 (구간이 넓어 걸침)"
    print(f"판정 (메모 7절 규칙): {verdict}")
    print(f"곡선: {resolve(a.out)}")

if __name__ == "__main__":
    main()