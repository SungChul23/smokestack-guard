from pathlib import Path
import numpy as np
from src.pixel_eval import boxes_to_mask, date_of, label_path_of, paired_bootstrap, recall_at_fa

def test_label_path_and_date():
    assert label_path_of("d/frissewind/label/images/kofa1__2023-05-01__abc__00320.jpg") == Path("d/frissewind/label/labels/kofa1__2023-05-01__abc__00320.txt")
    assert label_path_of("d/ijmond/images/all/kooks_1__2024-03-18T12-07-47Z_frame_1.jpg") == Path("d/ijmond/labels/all/kooks_1__2024-03-18T12-07-47Z_frame_1.txt")
    assert date_of("x/kofa1__2023-05-01__abc__00320.jpg") == "2023-05-01"
    assert date_of("x/kooks_1__2024-03-18T12-07-47Z_frame_1.jpg") == "2024-03-18"
    assert date_of("x/AoF06723.jpg") == "AoF06723"                    # 날짜 없는 이름은 그대로

def test_boxes_to_mask():
    m = boxes_to_mask(["0 0.25 0.5 0.5 0.5", "bad line"], w = 8, h = 4)  # 가로 0~4, 세로 1~3
    assert m.sum() == 8 and m[1:3, 0:4].all()

def test_recall_at_fa_picks_best_allowed_threshold():
    # 임계값 3개: 낮을수록 많이 칠함
    hits = np.array([[1, 1, 0], [1, 0, 0], [1, 1, 1], [0, 0, 0]], dtype = bool)   # 재현율 0.75, 0.5, 0.25
    fas = np.array([[1, 0, 0], [1, 1, 0], [0, 0, 0], [0, 0, 0]], dtype = bool)    # 오경보 0.5, 0.25, 0.0
    assert recall_at_fa(hits, fas, 0.25) == (0.5, 0.25, 1)
    assert recall_at_fa(hits, fas, 0.0) == (0.25, 0.0, 2)
    all_fa = np.ones((2, 3), dtype = bool)
    assert recall_at_fa(hits, all_fa, 0.1) == (0.0, None, None)                     # 만족하는 임계값 없음

def test_paired_bootstrap_same_model_is_zero_and_better_model_positive():
    rng = np.random.default_rng(1)
    hits = rng.random((40, 5)) < np.linspace(0.9, 0.3, 5)
    fas = rng.random((60, 5)) < np.linspace(0.2, 0.0, 5)
    pos_g = [f"d{i % 10}" for i in range(40)]
    neg_g = [f"d{i % 10}" for i in range(60)]
    assert paired_bootstrap(pos_g, neg_g, (hits, fas), (hits, fas), 0.05, n = 200) == (0.0, 0.0, 0.0)
    better = hits | (rng.random((40, 5)) < 0.5)                                    # 같은 오경보, 더 많이 맞힘
    point, lo, hi = paired_bootstrap(pos_g, neg_g, (hits, fas), (better, fas), 0.05, n = 200)
    assert point > 0 and lo > 0