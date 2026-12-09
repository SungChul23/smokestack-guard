import pytest
from src.synth_video import plan_frames

# 구간 길이대로 프레임이 만들어지고, 연기 구간이 정답이 됨
def test_frame_count_and_truth():
    frames, truth = plan_frames([("gap", 2), ("smoke", 3), ("gap", 1)], fps = 10, hold = 1.0)
    assert len(frames) == 60
    assert truth == [(2.0, 5.0)]

# 연기 이미지 한 장을 hold초 동안 보여준 뒤 다음 장으로 넘어감
def test_smoke_image_hold():
    frames, _ = plan_frames([("smoke", 2)], fps = 2, hold = 1.0)
    assert frames == [("smoke", 0), ("smoke", 0), ("smoke", 1), ("smoke", 1)]

# 연기 구간이 여러 번이면 이미지 순번이 이어짐(같은 사진 반복 방지)
def test_image_index_continues():
    frames, truth = plan_frames([("smoke", 1), ("gap", 1), ("smoke", 1)], fps = 1, hold = 1.0)
    assert [f for f in frames if f[0] == "smoke"] == [("smoke", 0), ("smoke", 1)]
    assert truth == [(0.0, 1.0), (2.0, 3.0)]

# 모르는 구간이 있다면 오류
def test_bad_kind():
    with pytest.raises(ValueError):
        plan_frames([("fog", 1)], fps = 1, hold = 1.0)