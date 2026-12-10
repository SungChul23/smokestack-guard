import random
import numpy as np
from src.unet_aug import hsv, mosaic4, scale_shift, yolo_augment

W, H = 8, 6

def solid(v, m):
    '''
        한 색 이미지와 한 값 마스크
    '''
    return np.full((H, W, 3), v, dtype = np.uint8), np.full((H, W), m, dtype = np.uint8)

def test_mosaic4_center_exact_quadrants():
    '''
        중심이 캔버스 가운데면 네 장이 네 칸을 정확히 채움
    '''
    items = [solid(10, 1), solid(20, 0), solid(30, 1), solid(40, 0)]
    img, mask = mosaic4(items, W, H, center = (W, H))
    assert img.shape == (2 * H, 2 * W, 3) and mask.shape == (2 * H, 2 * W)
    assert (img[:H, :W] == 10).all() and (img[:H, W:] == 20).all()
    assert (img[H:, :W] == 30).all() and (img[H:, W:] == 40).all()
    assert mask[:H, :W].all() and not mask[:H, W:].any() and mask[H:, :W].all()

def test_mosaic4_off_center_pads():
    '''
        중심이 치우치면 남는 곳은 회색 114, 마스크 0
    '''
    items = [solid(10, 1)] * 4
    img, mask = mosaic4(items, W, H, center = (W // 2, H // 2))
    assert (img[-1, 1] == 114).all() and mask[-1, 1] == 0
    assert mask.sum() == 108

def test_scale_shift_identity_and_half():
    '''
        배율 1, 이동 0이면 그대로
    '''
    img, mask = solid(50, 1)
    i2, m2 = scale_shift(img, mask, W, H, scale = 1.0, tx = 0, ty = 0)
    assert (i2 == img).all() and (m2 == mask).all()
    big = np.ones((40, 80), dtype = np.uint8)
    _, m3 = scale_shift(np.zeros((40, 80, 3), np.uint8), big, 80, 40, scale = 0.5, tx = 0, ty = 0)
    assert m3.sum() == 20 * 40
    assert set(np.unique(m3)) <= {0, 1}

def test_hsv_zero_gain_keeps_and_dark():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 256, (H, W, 3), dtype = np.uint8)
    same = hsv(img, 0, 0, 0)
    assert np.abs(same.astype(int) - img).max() <= 4 
    dark = hsv(img, 0, 0, -0.5)
    assert dark.mean() < img.mean() * 0.6

def test_yolo_auugment_shapes_and_binary():
    '''
        mosaic을 켜든 끄든 출력은 (H, W), 마스크는 0/1, 메모리 연속
    '''
    items = [solid(10 * (k + 1), k % 2) for k in range(4)]
    for use_mosaic in (True, False):
        img, mask = yolo_augment(items if use_mosaic else items[:1], W, H, random.Random(0), use_mosaic)
    assert img.shape == (H, W, 3) and mask.shape == (H, W)
    assert img.flags["C_CONTIGUOUS"] and set(np.unique(mask)) <= {0, 1}
