'''
- SAM 2 마스크 한 장의 품질 지표: 이미지 대비 넓이, 박스 대비 넓이, 조각 수
- 마스크 1만 개 이상을 일일이 볼 수 없기에 이상한 마스크 먼저 걸러냄
- ex: 박스 대비 넓이가 1에 가까우면 박스를 통째로 칠한 것, 0에 가까우면 거의 못 잡은 것, 조각이 많으면 배경이 섞인 것
'''
import cv2
import numpy as np

def mask_area_ratio(mask):
    '''
        마스크가 이미지에서 차지하는 비율 (0~1)
    '''
    m = np.asarray(mask) != 0
    return float(m.sum() / m.size)

def mask_to_box_ratio(mask, px_box):
    '''
        박스 넓이 대비 마스크 픽셀 수
        마스크가 박스 밖으로 나가면 1을 넘을 수 있음
    '''
    x1, y1, x2, y2 = px_box
    box_area = (x2 - x1) * (y2 - y1)
    if box_area <= 0:
        raise ValueError("박스 넓이가 0")
    return float((np.asarray(mask) != 0).sum() / box_area)

def n_components(mask):
    '''
        서로 붙어 있지 않은 덩어리 수
        빈 마스크는 0
    '''
    m = (np.asarray(mask) != 0).astype(np.uint8)
    n, _ = cv2.connectedComponents(m, connectivity = 8)
    return n - 1