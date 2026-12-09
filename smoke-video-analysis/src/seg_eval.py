'''
- 인스턴스 마스크 평가: 예측 마스크와 정답 마스크를 짝지어 IoU 기준별로 맞춤(TP) 여부를 정함
- 학습한 seg모델과 학습 없는 2단계를 같은 잣대로 비굥하기 위해 Mask mAP를 계산해야 함
- IoU 기준마다 IoU가 큰 쌍부터, 예측 하나와 정답 하나는 한 번씩만 짝지음
'''
import cv2
import numpy as np

IOU_THRS = np.linspace(0.5, 0.95, 10)      # mAP50~95d의 IoU별 단계

def label_to_masks(lines, w, h):
    '''
        YOLO seg 라벨 줄들 -> 덩어리마다 이진 마스크 (h, w)
        좌표가 0~1이라 이미지 크기를 곱해 픽셀로 바꿈
    '''
    masks = []
    for line in lines:
        v = line.split()
        if len(v) < 7:
            continue
        pts = np.array(v[1:], dtype = np.float32).reshape(-1, 2) * [w, h]
        m = np.zeros((h, w), dtype = np.uint8) 
        cv2.fillPoly(m, [np.round(pts).astype(np.int32)], 1)
        masks.append(m.astype(bool))
    return masks

def iou_matrix(preds, gts):
    '''
        preds: 예측 마스크 N개, gts: 정답 마스크 M개 -> (N, M) IoU 행렬
    '''
    if len(preds) == 0 or len(gts) == 0:
        return np.zeros((len(preds), len(gts)))
    p = np.stack(preds).reshape(len(preds), -1).astype(np.float32)
    g = np.stack(gts).reshape(len(gts), -1).astype(np.float32)
    inter = p @ g.T
    union = p.sum(1)[:, None] + g.sum(1)[None, :] - inter
    return inter / np.maximum(union, 1)

def match_tp(iou, thrs = IOU_THRS):
    '''
        iou: (예측 수, 정답 수) -> (예측 수, 기준 수) bool. True면 그 IoU 기준에서 맞춘 예측
    '''
    tp = np.zeros((iou.shape[0], len(thrs)), dtype = bool)
    for i, t in enumerate(thrs):
        used = np.zeros(iou.shape[1], dtype = bool)               # 이미 짝지은 정답 표시
        for p in range(iou.shape[0]):                                                   # 점수 높은 예측부터
            cand = np.where((iou[p] >= t) & ~used)[0]                                   # 기준 이상이면서 남은 정답
            if len(cand):
                g = cand[np.argmax(iou[p, cand])]                                  # 그중 IoU가 가장 큰 정답
                used[g] = True
                tp[p, i] = True
    return tp
