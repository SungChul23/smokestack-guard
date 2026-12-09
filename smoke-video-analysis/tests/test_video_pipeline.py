import pytest
from src.video_pipeline import analyze, latest_row_index, analyze_iter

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

def kinds(values, **kw):
    args = dict(dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2, window = 1)
    args.update(kw)
    return list(analyze_iter(frames_of(values), fake_detect, **args))

# 확정 순간에 "confirmed"가 프레임 기록보다 먼저 나오고, 시작 시각은 연속 구간의 첫 프레임
def test_iter_confirmed_record():
    recs = kinds([0, 1, 1, 1, 0, 0, 0])
    conf = [(n, item) for k, n, item in recs if k == "confirmed"]
    assert len(conf) == 1
    n, info = conf[0]
    assert n == 1 and info["t"] == 1.0 and info["start"] == 0.5
    i = [k for k, _, _ in recs].index("confirmed")
    assert recs[i + 1][0] == "frame" and recs[i + 1][2]["t"] == 1.0

# 끝나면 "ended"에 이벤트가 담기고, 번호가 확정 떄와 같음
def test_iter_ended_record():
    recs = kinds([0, 1, 1, 1, 0, 0, 0])
    ended = [(n, ev) for k, n, ev in recs if k == "ended"]
    assert [(n, ev.start, ev.end, ev.ended_by) for n, ev in ended] == [(1, 0.5, 2.0, "off")]

# 이벤트가 두 개면 번호가 1, 2
def test_iter_event_number():
    recs = kinds([1, 1, 0, 0, 1, 1, 0, 0])
    assert [n for k, n, _ in recs if k == "confirmed"] == [1, 2]

# 프레임이 None이면 끊김 :진행 중인 이벤트를 "gap"으로 닫음
def test_iter_gap_closes_event():
    frames = [(0.0, 1), (0.5, 1), (1.0, 1), (1.5, None), (9.0, 0)]
    recs = list(analyze_iter(frames, fake_detect, dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2))
    ended = [ev for k, _, ev in recs if k == "ended"]
    assert [(ev.start, ev.end, ev.ended_by) for ev in ended] == [(0.0, 1.5, "gap")]

# 시각이 max_gap보다 크게 벌어져도 끊김
def test_iter_time_gap():
    frames = [(0.0, 1), (0.5, 1), (1.0, 1), (30.0, 1)]
    recs = list(analyze_iter(frames, fake_detect, dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2, max_gap = 5))
    assert [ev.ended_by for k, _, ev in recs if k == "ended"] == ["gap"]

# 끊김 전에 확정 대기 중이던 프레임을 버림
def test_iter_gap_resets_pending():
    frames = [(0.0, 1), (0.5, None), (1.0, 1)]
    recs = list(analyze_iter(frames, fake_detect, dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2))
    assert [k for k, _, _ in recs if k == "confirmed"] == []

# detect가 conf를 주변 프레임 기록에 최고 신뢰도가 남음
def test_iter_conf_max():
    def det(frame):
        return {"boxes": [BOX, BOX], "conf": [0.3, 0.8]} if frame == 1 else {"boxes": []}
    recs = list(analyze_iter(frames_of([1, 0]), det, dt = 0.5, thr_on = 0.01, n_on = 2, m_off = 2))
    rows = [item for k, _, item in recs if k == "frame"]
    assert rows[0]["conf_max"] == 0.8 and rows[1]["conf_max"] is None
    assert rows[0]["area"] == pytest.approx(4.0)