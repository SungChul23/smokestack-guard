import numpy as np
import pytest
from src.metrics import mask_iou

def test_mask_iou():
    a = np.zeros((4, 4), np.uint8); a[:2] = 255     # 위 절반
    b = np.zeros((4, 4), np.uint8); b[:, :2] = 1    # 왼쪽 절반
    assert mask_iou(a, a) == 1.0
    assert mask_iou(a, 255 - a) == 0.0
    assert mask_iou(a, b) == pytest.approx(4 / 12)                                             # 교집합 4, 합집합 12

# 둘 다 비면 1.0, 크기가 다르면 오류
def test_mask_iou_empty_and_shape():
    z = np.zeros((3, 3))
    assert mask_iou(z, z) == 1.0
    with pytest.raises(ValueError):
        mask_iou(z, np.zeros((2, 3)))