import pytest
from src.boxes import area_ratio, to_pixel, fire_points

# 정규화 -> 픽셀
def test_to_pixel():
    assert to_pixel((0.5, 0.5, 0.2, 0.4), 100, 50) == pytest.approx((40, 15, 60, 35))

# 이미지 밖으로 나간 부분은 잘림
def test_to_pixel_clips():
    assert to_pixel((0.05, 0.5, 0.2, 0.2), 100, 100) == pytest.approx((0, 40, 15, 60))

# 완전히 밖으거나 넓이가 0이면 None
def test_to_pixel_none():
    assert to_pixel((1.5, 0.5, 0.2, 0.2), 100, 100) is None
    assert to_pixel((0.5, 0.5, 0.0, 0.2), 100, 100) is None

def test_area_ratio():
    assert area_ratio((0, 0, 50, 10), 100, 100) == pytest.approx(0.05)

def test_fire_points_center_of_overlap():
    smoke = (0, 0, 100, 100)
    fire = (80, 80, 120, 120)
    assert fire_points(smoke, [fire]) == [(90.0, 90.0)]

def test_fire_points_fire_inside_smoke():
    assert fire_points((0, 0, 100, 100), [(20, 40, 40, 60)]) == [(30.0, 50.0)]

def test_fire_points_skip_not_overlapping():
    assert fire_points((0, 0, 100, 100), [(150, 0, 200, 50), (100, 0, 150, 50)]) == []

def test_fire_points_none_and_empty():
    assert fire_points((0, 0, 100, 100), []) == []
    assert fire_points((0, 0, 100, 100), [None]) == []
