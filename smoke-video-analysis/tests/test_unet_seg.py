import numpy as np
from src.unet_seg import label_to_semantic, prob_to_instances

def test_label_to_semantic_union():
    '''
        떨어진 사각형 두 개 -> 둘 다 1인 마스크 하나
    '''
    lines = ["0 0.1 0.1 0.3 0.1 0.3 0.3 0.1 0.3", "0 0.6 0.6 0.8 0.6 0.8 0.8 0.6 0.8"]
    m = label_to_semantic(lines, w = 100, h = 100)
    assert m.dtype == np.uint8
    assert m[20, 20] == 1 and m[70, 70] == 1 and m[50, 50] == 0

def test_label_to_semantic_box_or_empty():
    '''
        박스 라벨과 빈 파일은 빈 마스크 
    '''
    assert label_to_semantic(["0 0.5 0.5 0.2 0.2"], w = 10, h = 10).sum() == 0
    assert label_to_semantic([], w = 10, h = 10).sum() == 0

def test_prob_to_instances_components_and_scores():
    prob = np.zeros((20, 20), dtype = np.float32)
    prob[2:6, 2:6] = 0.6
    prob[10:15, 10:15] = 0.9
    prob[18, 18] = 0.95
    out = prob_to_instances(prob, thr = 0.5, min_area = 2)
    assert [round(s, 2) for _, s in out] == [0.9, 0.6]
    assert out[0][0].sum() == 25 and out[1][0].sum() == 16

def test_prob_to_instances_threshold():
    prob = np.full((10, 10), 0.4, dtype = np.float32)
    assert prob_to_instances(prob, thr = 0.5) == []
    assert len(prob_to_instances(prob, thr = 0.3)) == 1
