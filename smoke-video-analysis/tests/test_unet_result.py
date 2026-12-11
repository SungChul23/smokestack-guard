import numpy as np
from src.unet_seg import prob_to_result

def test_prob_to_result_shape_and_values():
    prob = np.zeros((20, 40), dtype = np.float32)
    prob[2:6, 4:12] = 0.9                       # 덩어리 1: 4x8 = 32픽셀
    prob[10:14, 30:34] = 0.6                    # 덩어리 2: 4x4 = 16픽셀
    r = prob_to_result(prob, thr = 0.5)
    assert set(r) == {"boxes", "conf", "area", "polys"}
    assert np.allclose(r["conf"], [0.9, 0.6])                   # 확신 높은 순
    assert np.allclose(r["boxes"][0], [8 / 40, 4 / 20, 8 / 40, 4 / 20])
    assert abs(r["area"] - 48 / 800 * 100) < 1e-6               # 화면 대비 % (6%)
    assert len(r["polys"]) == 2

def test_prob_to_result_empty():
    r = prob_to_result(np.full((20, 40), 0.2, dtype = np.float32), thr = 0.5)
    assert r == {"boxes": [], "conf": [], "area": 0.0, "polys": []}