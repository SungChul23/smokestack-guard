'''
- 이진 마스크 -> YOLO Segmentation 라벨(폴리곤) 변환 검증
- YOLO seg 라벨 한 줄 = 클래스 x1 y1 x2 y2...
'''
import numpy as np
import pytest
from src.seg_labels import mask_to_polygons, polygon_line, mask_area_polys

def square(h = 100, w = 200, box = (20, 10, 60, 50)):
    '''
        h x w 빈 마스크에 (x1, y1, x2, y2) 사각형 하나
    '''
    m = np.zeros((h, w), dtype = bool)
    x1, y1, x2, y2 = box
    m[y1:y2, x1:x2] = True
    return m

def test_one_square_one_polygon_with_four_corners():
    polys = mask_to_polygons(square(), min_area = 10)
    assert len(polys) == 1
    assert len(polys[0]) == 4
    xs, ys = [p[0] for p in polys[0]], [p[1] for p in polys[0]]
    assert min(xs) == 20 and max(xs) == 59 and min(ys) == 10 and max(ys) == 49

def test_two_blobs_two_polygons():
    m = square() | square(box = (120, 60, 150, 90))
    assert len(mask_to_polygons(m, min_area = 10)) == 2

def test_tiny_blob_is_dropped():
    m = square() | square(box = (150, 80, 152, 82))
    assert len(mask_to_polygons(m, min_area = 10)) == 1

def test_empty_mask_no_polygon():
    assert mask_to_polygons(np.zeros((10, 10), bool), min_area = 1) == []

def test_polygon_line_normalized():
    line = polygon_line([(0, 0), (200, 0), (200, 100)], w = 200, h = 100)
    assert line == "0 0.000000 0.000000 1.000000 0.000000 1.000000 1.000000"

def test_polygon_line_needs_three_points():
    with pytest.raises(ValueError):
        polygon_line([(0, 0), (10, 10)], w = 100, h = 100)

def test_mask_area_polys():
    m = np.zeros((20, 40), dtype = np.uint8)
    m[5:15, 10:30] = 1
    area, polys = mask_area_polys(m)
    assert area == pytest.approx(25.0)
    assert len(polys) == 1
    xs = [x for x, _ in polys[0]]
    ys = [y for _, y in polys[0]]
    assert min(xs) == pytest.approx(10 / 40) and max(xs) == pytest.approx(29 / 40)
    assert min(ys) == pytest.approx(5 / 20) and max(ys) == pytest.approx(14 / 20)

def test_mask_area_polys_empty():
    area, polys = mask_area_polys(np.zeros((10, 10)))
    assert area == 0
    assert polys == []

