'''
- 이전 마스크 두 장의 IoU (SAM 2 마스크 vs IJmond 정답 마스크)
- segmentation 품질 기본 지표
- 박스 IoU와 달리 픽셀 단위로 겹침을 잼
'''
import numpy as np

def mask_iou(a, b):
    '''
        a, b: 같은 크기의 마스크(0이 아니면 연기)
        반환: 교집합 / 합집합
        둘 다 비어있으면 1.0
    '''
    a, b = np.asarray(a) != 0, np.array(b) != 0
    if a.shape != b.shape:
        raise ValueError(f"마스크 크기가 다름: {a.shape} vs {b.shape}")
    union = np.logical_or(a, b).sum()
    if union == 0:
        return 1.0
    return float(np.logical_and(a, b).sum() / union)
