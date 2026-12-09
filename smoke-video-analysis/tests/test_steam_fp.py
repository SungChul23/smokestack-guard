import pytest
from src.steam_fp import candidates, expand, iou, summarize

# IoU: 같으면 1, 안 겹치면 0, 절반 겹치면 1/3
def test_iou():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0
    assert iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(50 / 150)

# 정답이 조금이라도 크게 겹치면 후보가 아님
def test_candidates_no_gt():
    gts = [(0, 0, 10, 10)]
    preds = [((0, 0, 10, 10), 0.9), ((100, 100, 110, 110), 0.5), ((8, 0, 18, 10), 0.4)]
    out = candidates(preds, gts, iou_max = 0.1)
    assert [o[0] for o in out] == [(100, 100, 110, 110)]

# 정답이 없는 이미지면 모든 예측이 후보
def test_candidates_drop_matched():
    assert len(candidates([((0, 0, 5, 5), 0.3)], [])) == 1

# 넓히기: 중심 유지, 이미지 밖은 잘림
def test_expand():
    assert expand((40, 40, 60, 60), 100, 100, 2.0) == (30, 30, 70, 70)
    assert expand((0, 0, 20, 20), 100, 100, 2.0) == (0, 0, 30, 30)

# 집계: 같은 이미지의 steam박스 2개는 이미지 1장으로 셈, 빈칸은 미분류
def test_summarize():
    rows = [{"file": "a", "kind": "steam"}, {"file": "a", "kind": "Steam"}, 
            {"file": "b", "kind": "smoke"}, {"file": "c", "kind": ""}]
    s = summarize(rows, n_images = 10)
    assert s["boxes"] == {"steam": 2, "smoke": 1}
    assert s["images"] == {"steam": 1, "smoke": 1, "other": 0}
    assert s["steam_image_rate"] == pytest.approx(0.1)
    assert s["unclassified"] == 1
    with pytest.raises(ValueError):
        summarize(rows, n_images = 0)