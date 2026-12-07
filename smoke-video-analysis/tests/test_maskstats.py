import numpy as np
import pytest
from src.maskstats import mask_area_ratio, mask_to_box_ratio, n_components

def square(size, x1, y1, x2, y2):
    '''
        size x size 빈 마스크에 [y1:y2, x1:x2]만 255
    '''
    m = np.zeros((size, size), np.uint8)
    m[y1:y2, x1:x2] = 255
    return m

# 이미지 대비 넓이
def test_mask_area_ratio():
    assert mask_area_ratio(square(10, 0, 0, 5, 2)) == pytest.approx(0.1)
    assert mask_area_ratio(np.zeros((4, 4))) == 0.0

# 박스 대비 넓이: 박스를 꽉 채우면 1, 절반이면 0.5
def test_mask_to_box_ratio():
    m = square(10, 0, 0, 4, 4)
    assert mask_to_box_ratio(m, (0, 0, 4, 4)) == pytest.approx(1.0)
    assert mask_to_box_ratio(m, (0, 0, 8, 4)) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        mask_to_box_ratio(m, (3, 3, 3, 5))

# 조각 수: 떨어진 두 덩어리는 2, 대각선으로 맞닿으면 1, 빈 마스크는 0
def test_n_components():
    m = square(10, 0, 0, 2, 2) | square(10, 5, 5, 7, 7)
    assert n_components(m) == 2
    d = np.zeros((3, 3), np.uint8); d[0, 0] = d[1, 1] = 1
    assert n_components(d) == 1
    assert n_components(np.zeros((3, 3))) == 0
    