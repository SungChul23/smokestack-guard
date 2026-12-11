import numpy as np
from src.pixel_eval import false_alarm, pixel_stats

def mask(h, w, box = None):
    # box = (y1, y2, x1, x2) 칠한 사각형
    m = np.zeros((h, w), dtype = bool)
    if box:
        y1, y2, x1, x2 = box
        m[y1:y2, x1:x2] = True
    return m

def test_pixel_stats_sums_over_all_images():
    gts = [mask(10, 10, (0, 4, 0, 5)), mask(10, 10)]              # 연기 20픽셀 1장 + 연기 없는 1장
    preds = [mask(10, 10, (0, 4, 0, 10)), mask(10, 10, (0, 1, 0, 1))]
    s = pixel_stats(preds, gts)
    assert abs(s["iou"] - 20 / 41) < 1e-9                          # 겹침 20, 합집합 40 + 연기 없는 장 1
    assert abs(s["p"] - 20 / 41) < 1e-9 and s["r"] == 1.0
    assert abs(s["dice"] - 40 / 61) < 1e-9
    assert s["n_smoke"] == 1 and s["img_recall"] == 1.0 and s["img_mean_iou"] == 0.5

def test_image_recall_and_false_alarm_use_area_threshold():
    big, tiny = mask(100, 100, (0, 2, 0, 1)), mask(100, 100, (0, 1, 0, 1))   # 0.02%, 0.01%
    empty = mask(100, 100)
    assert false_alarm([big, tiny, empty, empty], thr_area = 0.01) == 0.5    # 0.01% 이상이면 칠한 것
    assert false_alarm([big, tiny, empty, empty], thr_area = 0.015) == 0.25
    s = pixel_stats([empty, tiny], [big, big])
    assert s["img_recall"] == 0.5