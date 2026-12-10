'''
- kooks_1_val에서 Mask mAP50 / mAP50-95를 같은 코드로 계산
- --mode seg: YOLO seg 모델
- --mode two-stage: Detection -> SAM 2 마스크
- 학습한 모델과 학습 없는 조합을 공평하게 비교하기 위해 정답, 짝짓기, AP 계산이 같게 설정
- 마스크는 1/4 해상도로 줄여 비교
'''
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.seg_eval import iou_matrix, label_to_masks, match_tp
from src.unet_seg import prob_to_instances

EVAL_H, EVAL_W = 270, 480       # 평가 해상도 (1920x1080의 1/4)
OPS_CONF = 0.15                 # 운영 conf (D05 채택값). 박스 수 참고용

def parse_args():
    ap = argparse.ArgumentParser(description = "같은 코드로 Mask mAP 계산 (YOLO seg / Detection + SAM 2)")
    ap.add_argument("--mode", required = True, choices = ["seg", "two-stage", "unet"])
    ap.add_argument("--unet-thr", type = float, default = 0.5, help = "unet: 덩어리로 볼 픽셀 확률 임계값 (메모 6장)")
    ap.add_argument("--model", required = True, help = "seg: seg 가중치, two-stage: Detection 가중치(D05)")
    ap.add_argument("--list", default = "data/ijmond_seg_yolo/lists/kooks_1_val.txt", help = "평가 이미지 목록")
    ap.add_argument("--conf", type = float, default = 0.001, help = "mAP는 conf 전 구간을 훑으므로 낮게 (val 기본값)")
    ap.add_argument("--max-det", type = int, default = 300)
    ap.add_argument("--config", default = "configs/sam2.1/sam2.1_hiera_t.yaml", help = "SAM 2 설정")
    ap.add_argument("--checkpoint", default = "weights/sam2.1_hiera_tiny.pt", help = "SAM 2 가중치")
    ap.add_argument("--chunk", type = int, default = 16, help = "SAM 2에 한 번에 넣을 박스 수 (GPU 메모리)")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def label_path(img_path):
    p = Path(img_path)
    return p.parents[2] / "labels" / p.parent.name / (p.stem + ".txt")

def main():
    a = parse_args()
    import cv2
    import numpy as np
    import torch
    from ultralytics import YOLO
    from ultralytics.utils.metrics import ap_per_class
    from ultralytics.utils.ops import scale_masks

    if a.mode == "unet":
        from src.unet_infer import load_unet, predict_prob
        unet = load_unet(str(resolve(a.model)))
    else:
        model = YOLO(str(resolve(a.model)))
    predictor = None
    if a.mode == "two-stage":
        from sam2.build_sam import build_sam2
        from sam2.sam2_image_predictor import SAM2ImagePredictor
        predictor = SAM2ImagePredictor(build_sam2(a.config, str(resolve(a.checkpoint)), device = "cuda"))

    images = resolve(a.list).read_text(encoding = "utf-8").split()
    tps, confs, secs = [], [], []
    n_gt, n_ops = 0, 0
    for img_path in images:
        img = cv2.imread(img_path)
        lp = label_path(img_path)
        lines = lp.read_text(encoding = "utf-8").splitlines() if lp.exists() else []
        gts = label_to_masks(lines, w = EVAL_W, h = EVAL_H)
        n_gt += len(gts)

        t0 = time.time()
        preds = []
        if a.mode == "unet":
            # [U-Net 추가] 확률맵 -> 연결 성분마다 예측 하나 (점수 = 성분 안 평균 확률)
            inst = prob_to_instances(predict_prob(unet, img, EVAL_W, EVAL_H), thr = a.unet_thr)
            preds = [m for m, _ in inst]
            conf = np.array([s for _, s in inst], dtype = np.float32)
        else:
            # [U-Net 추가] 여기부터는 기존 코드를 한 칸 안으로 들여씀
            r = model.predict(img, imgsz = 640, conf = a.conf, iou = 0.7, max_det = a.max_det, verbose = False)[0]
            conf = r.boxes.conf.cpu().numpy()
            if len(conf) and a.mode == "seg":
                # 모델 입력 크기의 마스크 -> 여백을 빼고 평가 해상도로
                m = scale_masks(r.masks.data[None], (EVAL_H, EVAL_W))[0]
                preds = list((m > 0.5).cpu().numpy())
            elif len(conf):
                boxes = r.boxes.xyxy.cpu().numpy()
                with torch.inference_mode(), torch.autocast("cuda", dtype = torch.bfloat16):
                    predictor.set_image(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))       # 이미지 인코딩은 한 번만
                    for i in range(0, len(boxes), a.chunk):
                        ms, _, _ = predictor.predict(box = boxes[i:i + a.chunk], multimask_output = False)
                        ms = ms.reshape(-1, *ms.shape[-2:])     # 박스 1개면 (1, H, W), 여러 개면 (N, 1, H, W)
                        for m in ms:
                            small = cv2.resize(m.astype(np.uint8), (EVAL_W, EVAL_H), interpolation = cv2.INTER_NEAREST)
                            preds.append(small.astype(bool))
        secs.append(time.time() - t0)
        n_ops += int((conf >= OPS_CONF).sum())

        tps.append(match_tp(iou_matrix(preds, gts)))
        confs.append(conf)

    tp, conf = np.concatenate(tps), np.concatenate(confs)
    res = ap_per_class(tp, conf, np.zeros(len(conf)), np.zeros(n_gt))
    p, r_, ap = res[2], res[3], res[5]       # P, R(F1 최대 지점), AP (클래스 수, 10)

    print(f"[{a.mode}] {a.model}")
    print(f"이미지 {len(images)}장, 정답 {n_gt}개, 예측 {len(conf)}개 (conf {a.conf})")
    print(f"Mask P {p.mean():.3f}  R {r_.mean():.3f}  mAP50 {ap[:, 0].mean():.3f}  mAP50-95 {ap.mean():.3f}")
    print(f"이미지당 {np.mean(secs):.2f}초 (conf {a.conf} 기준), conf {OPS_CONF} 이상 박스 이미지당 {n_ops / len(images):.1f}개")

if __name__ == "__main__":
    main()