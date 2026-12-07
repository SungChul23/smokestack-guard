'''
- IJmond 정답 마스크 다루기: 이진화, 옅은 여기 비율, 외접 박스, 크롭의 원본 이름
- 카메라 추출은 이미 ijmond_eval.camera_of에 있음
'''
import numpy as np
import pytest
from src.ijmond import binarize, bbox_of, low_opacity_share, source_of, pick_crops

def gt():
    '''
        5x6 정답: 255 2칸, 155 2칸
    '''
    m = np.zeros((5, 6), dtype = np.uint8)
    m[1, 2] = m[1, 3] = 255
    m[2, 3] = m[3, 4] = 155
    return m

def test_binarize_merges_155_and_255():
    b = binarize(gt())
    assert b.dtype == bool and b.sum() == 4

def test_binarize_three_channel_mask():
    m3 = np.stack([gt()] * 3, axis = -1)
    assert (binarize(m3) == binarize(gt())).all()

def test_low_opacity_share():
    assert low_opacity_share(gt()) == pytest.approx(0.5)
    assert low_opacity_share(np.zeros((3, 3), np.uint8)) == 0.0

def test_bbox_of_is_outer_box_with_exclusive_end():
    assert bbox_of(binarize(gt())) == (2, 1, 5, 4)

def test_source_of_strips_crop_siffix():
    crop = "kooks_2__2024-08-28T10-06-56Z_frame_1743_jpg.rf.d5bc_crop_3.png"
    full = "kooks_2__2024-08-28T10-06-56Z_frame_1743_jpg.rf.d5bc.jpg"
    assert source_of(crop) == source_of(full) == "kooks_2__2024-08-28T10-06-56Z_frame_1743_jpg.rf.d5bc"

def crops(cam, n_src, per_src):
    '''
        카메라 캠에서 원본 n_src개, 원본마다 크롭 per_src장
    '''
    return [f"{cam}__2024-01-01T00-00-00Z_frame_{s}_jpg.rf.x{s}_crop_{c}.png" for s in range(n_src) for c in range(1, per_src + 1)]

def test_pick_crops_one_per_source():
    picked = pick_crops(crops("kooks_1", 5, 3), cap = 10, seed = 0)
    assert len(picked) == 5
    assert len({source_of(n) for n in picked}) == 5

def test_pick_crops_per_camera_keeps_small_camera():
    names = crops("kooks_2", 50, 2) + crops("hoogovens_6_7", 3, 2)
    picked = pick_crops(names, cap = 10, seed = 0)
    cams = [n.split("__")[0] for n in picked]
    assert cams.count("kooks_2") == 10
    assert cams.count("hoogovens_6_7") == 3

def test_pick_crops_same_seed_same_result():
    names = crops("kooks_2", 30, 3)
    assert pick_crops(names, cap = 5, seed = 1) == pick_crops(list(reversed(names)), cap = 5, seed = 1)
