'''
- U-net 결과를 Yolo seg와 같은 잣대로 평가하기 위한 함수
- 학습 정답: 폴리곤 라벨을 합친 이진 마스크
- 평가: 확률 맵 -> 연결 성분마다 예측 하나
'''
import cv2
import numpy as np
from src.seg_eval import label_to_masks

def label_to_semantic(lines, w, h):
    '''
        YOLO seg 라벨 줄 들 -> 덩어리를 모두 합친 이진 마스크 (h, w) uint8 0/1
        박스 라벨이나 빈 파일은 빈 마스크
    '''
    out = np.zeros((h, w), dtype = np.uint8)
    for m in label_to_masks(lines, w = w, h = h):
        out |= m.astype(np.uint8)
    return out

def prob_to_instances(prob, thr = 0.5, min_area = 2):
    '''
        prob: (h, w) 0~1 확률맵 -> [(이진 마스크, 점수), ...] 점수 높은 순
        thr를 넘는 픽셀의 연결 성분 하나 = 예측 하나, min_area 픽셀 미만은 버림
    '''
    binary = (prob > thr).astype(np.uint8)
    n, comp = cv2.connectedComponents(binary, connectivity = 8)
    out = []
    for k in range(1, n):
        m = comp == k 
        if m.sum() < min_area:
            continue
        out.append((m, float(prob[m].mean())))
    return sorted(out, key = lambda x: -x[1])