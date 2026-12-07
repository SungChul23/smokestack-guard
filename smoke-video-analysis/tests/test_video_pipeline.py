import pytest
from src.video_pipeline import analyze, latest_row_index

# 모델 대신 쓰는 가짜 검출기: 프레임 값이 1이면 화면의 4%(0.2 x 0.2) 박스 하나, 0이면 없음
BOX = (0.5, 0.5, 0.2, 0.2)

def fake_detect(frame):
    return [BOX] if frame == 1 else []

def frames_of(values, dt = 0.5):
    '''
        0초부터 dt 간격의 (시각, 프레임) 목록
    '''
    return [(i * dt, v) for i, v in enumerate(values)]

def go(values, **kw):
    args = dict(dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2, window = 1)
    args.update(kw)
    return analyze(frames_of(values), fake_detect, **args)

# 프레임마다 한 줄씩 기록되고, 면적이 계산됨
def test_rows_per_frame():
    rows, _ = go([0, 1, 1, 0])
    assert [r["t"] for r in rows] == [0.0, 0.5, 1.0, 1.5]
    assert [r["n_boxes"] for r in rows] == [0, 1, 1, 0]
    assert [r["area"] for r in rows] == pytest.approx([0, 4, 4, 0])

# 박스 좌표도 기록(오버레이, 검수용)
def test_rows_keep_boxes():
    rows, _ = go([1, 0])
    assert rows[0]["boxes"] == [BOX] and rows[1]["boxes"] == []

# 가짜 검출기 결과로 이벤트 하나
def test_one_event():
    _, events = go([0, 1, 1, 1, 0, 0, 0])
    assert [(e.start, e.end) for e in events] == [(0.5, 2.0)]

# 영상 끝까지 이어지면 마지막 프레임 다음 시각에서 닫음
def test_event_closed_at_video_end():
    _, events = go([0, 1, 1, 1])
    (ev, ) = events
    assert (ev.end, ev.ended_by) == (2.0, "video_end")

# 빈 영상
def test_empty_video():
    assert go([]) == ([], [])

# 평활화는 기록용 곡선에서만 사용하고, 이벤트 판단은 원래 면적으로 진행
# (평균을 내면 한 프레임 오탐이 여러 프레임으로 퍼져 N프레임 조건을 통과할 가능성이 존재)
def test_smoothing_does_not_create_events():
    rows, events = go([0, 1, 0, 0, 0], window = 3)
    assert events == []
    assert rows[2]["area_smooth"] == pytest.approx(4 / 3)

# 각 프레임 시점에 이벤트가 진행중이였는지 표시 (오버레이용)
def test_rows_active_flag():
    rows, _ = go([0, 1, 1, 1, 0 ,0])
    assert [r["active"] for r in rows] == [False, False, True, True, True, False]

def fake_segment(frame):
    if frame == 1:
        return {"boxes": [BOX], "area": 1.5, "polys": [[(0.4, 0.4), (0.6, 0.4), (0.5, 0.6)]]}
    return {"boxes": [], "area": 0.0, "polys": []}

def test_segment_area_and_polys():
    rows, events = analyze(frames_of([0, 1, 1, 0, 0]), fake_segment, dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2, window = 1)
    assert [r["area"] for r in rows] == pytest.approx([0, 1.5, 1.5, 0, 0])
    assert rows[1]["polys"] == [[(0.4, 0.4), (0.6, 0.4), (0.5, 0.6)]]
    assert rows[0]["polys"] == []
    assert len(events) == 1

def test_detect_rows_have_empty_polys():
    rows, _ = go([1])
    assert rows[0]["polys"] == []

# overlay: 원본 프레임 시각마다 그 시각까지 가장 최근에 분석한 행을 고름
def test_latest_row_index():
    ts = [0.0, 0.5, 1.0]                                    # 분석한 프레임 시각 (2fps)
    got = [latest_row_index(ts, t) for t in [0.0, 0.2, 0.5, 0.99, 1.0, 3.0]]
    assert got == [0, 0, 1, 1, 2, 2]

