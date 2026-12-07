import numpy as np
from src.frisswind import in_train_period, sample_times, is_near_duplicate, frame_name, pick_frames, split_by_date, seg_drop_files, clip_to_box

# 학습기간: 2022~2023년만
def test_in_train_period():
    assert in_train_period("2022-01-01")
    assert in_train_period("2023-12-31")
    assert not in_train_period("2024-01-01")
    assert not in_train_period("2021-12-31")
    assert not in_train_period("")

# 뽑을 시각: 간격마다, 영상 길이 안에서, 최대 개수까지
def test_sample_times():
    assert sample_times(70, every = 15, start = 5) == [5, 20, 35, 50, 65]
    assert sample_times(70, every = 15, start = 5, max_n = 3) == [5, 20, 35]
    assert sample_times(3, every =15, start = 5) == []

# 거의 같은 프레임: 작게 줄인 흑백 이미지의 평균 차이가 기준보다 작으면 중복
def test_is_near_duplicate():
    a = np.full((90, 160), 100, dtype = np.uint8)
    b = a.copy()
    b[:10] = 110
    c = np.full((90, 160), 150, dtype = np.uint8)
    assert is_near_duplicate(a, b, thr = 4.0)
    assert not is_near_duplicate(a, c, thr = 4.0)

# 프레임 파일 이름: 카메라_날짜_영상ID_0.1초 단위 시각
def test_frame_name():
    assert frame_name("kofa1", "2023-06-01", "VQ50ZbuwXgg", 20) == "kofa1__2023-06-01__VQ50ZbuwXgg__00200.jpg"

# 라벨링할 프레임 고르기: 영상마다 시각순으로 고르게
def test_pick_frames_middle():
    rows = [{"file": f"v1_{i}", "video_id": "v1", "t": str(2 + i * 15)} for i in range(5)]
    rows.append({"file": "v2_0", "video_id": "v2", "t": "2"})
    assert [r["file"] for r in pick_frames(rows, per_video = 1)] == ["v1_2", "v2_0"]
    assert [r["file"] for r in pick_frames(rows, per_video = 2)] == ["v1_1", "v1_3", "v2_0"]

# 시각은 문자열이라도 숫자 순서로 정렬
def test_pick_frames_numeric_order():
    rows = [{"file": n, "video_id": "v", "t": t} for n, t in [("c", "47"), ("a", "2"), ("b", "17")]]
    assert [r["file"] for r in pick_frames(rows, per_video = 1)] == ["b"]

# 같은 파일 이름이 두 번 기록되어 있으면 한 번만 샘
def test_pick_frames_dedup():
    rows = [{"file": "a", "video_id": "v", "t": "2"}, {"file": "a", "video_id": "v", "t": "2"}]
    assert len(pick_frames(rows, per_video = 5)) == 1

# 날짜 단위 분할: 같은 날은 모두 같은 쪽, 시드가 같으면 같은 결과
def test_split_by_date():
    dates = [f"2023-01-{d:02d}" for d in range(1, 21)]
    s = split_by_date(dates + dates[:5], val_frac = 0.2, seed = 0)
    assert set(s) == set(dates)
    assert sum(v == "val" for v in s.values()) == 4
    assert s == split_by_date(dates, val_frac = 0.2, seed = 0)

# 검수에서 fail로 표시한 이미지는 이미지째 빼버림
def test_seg_drop_files():
    rows = [{"file": "a.jpg", "verdict": "ok"}, {"file": "b.jpg", "verdict": "fail"},
            {"file": "c.jpg", "verdict": "ok"}, {"file": "c.jpg", "verdict": "fail"}]
    assert seg_drop_files(rows) == {"b.jpg", "c.jpg"}

# 마스크가 사람이 그린 상자 밖으로 넘친 부분은 지움
def test_clip_to_box():
    m = np.ones((10, 10), dtype = np.uint8)
    out = clip_to_box(m, (2.0, 3.0, 6.0, 8.0))
    assert out.sum() == 4 * 5
    assert out[3:8, 2:6].all()
    assert m.sum() == 100