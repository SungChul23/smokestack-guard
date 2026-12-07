'''
- seg_eval.py 검사: 라벨 -> 마스크, IoU 행렬, IoU 기준별 짝짓기(TP)
- mAP는 어떤 예측이 어떤 정답을 맞췄는지를 세는 곳부터 시작하기에, 짝짓기가 틀리면 점수 전체가 틀려짐
'''
import numpy as np
from src.seg_eval import IOU_THRS, iou_matrix, label_to_masks, match_tp

def box_mask(y0, y1, x0, x1, h = 20, w = 20):
    '''
        테스트용 사각형 마스크
    '''
    m = np.zeros((h, w), dtype = bool)
    m[y0:y1, x0:x1] = True
    return m

def test_label_to_masks_one_per_line():
    '''
        라벨 두 줄이면 마스크 두 개, 크기는 (h, w)
    '''
    lines = ["0 0.1 0.1 0.4 0.1 0.4 0.4 0.1 0.4", "0 0.6 0.6 0.9 0.6 0.9 0.9"]
    masks = label_to_masks(lines, w = 100, h = 50)
    assert len(masks) == 2
    assert masks[0].shape == (50, 100)
    assert masks[0][12, 25]                                                                 # 사각형 안 (y 5~20, x 10~40)
    assert not masks[0][40, 80]                                                             # 사각형 밖

def test_label_to_masks_skips_short_line():
    '''
        빈 줄, 꼭짓점 3개 미만 줄은 건너뜀
    '''
    assert label_to_masks(["", "0 0.1 0.1 0.2 0.2"], w = 10, h = 10) == []

def test_iou_matrix_value():
    gt = box_mask(0, 10, 0, 10)
    preds = [box_mask(0, 10, 0, 10), box_mask(0, 8, 0, 9), box_mask(15, 20, 15, 20)]
    m = iou_matrix(preds, [gt])
    assert m.shape == (3, 1)
    assert np.allclose(m[:, 0], [1.0, 0.72, 0.0])

def test_iou_tp_by_thershold():
    '''
        예측이 없으면 (0, 정답 수)
    '''
    assert iou_matrix([], [box_mask(0, 5, 0, 5)]).shape == (0, 1)

def test_match_tp_by_threshold():
    '''
        IoU 0.72면 기준 0.50 ~ 0.70 다섯 단계에서만 맞춤
    '''
    tp = match_tp(np.array([[0.72]]))
    assert tp.shape == (1, 10)
    assert tp[0].tolist() == [True] * 5 + [False] * 5

def test_match_tp_one_gt_one_pred():
    '''
    정답 하나에 예측 둘이 겹치면 점수가 높은(앞에 있는) 예측이 가져감. IoU가 더 작아도 마찬가지
    '''
    tp = match_tp(np.array([[0.6], [0.9]]))
    assert tp[0, 0]
    assert not tp[1, 0]

def test_match_tp_no_gt():
    '''
        정답이 없으면 모든 예측이 틀림
    '''
    assert not match_tp(np.zeros((3, 0))).any()