import pytest
from src.temporal import sample_indices, union_area_pct, CausalSmoother, EventDetector

# 프레임 샘플링
## 30 fps 10초를 2fps로 고르면 0.5초 간격 20장
def test_sample_30fps():
    idx, times = sample_indices(300, 30, 2)
    assert idx == list(range(0, 300, 15))
    assert times[:3] == [0.0, 0.5, 1.0]

## 25fps처럼 나누어떨어지지 않아도 가장 가까운 프레임을 고름
def test_sample_25fps():
    idx, _ = sample_indices(100, 25, 2)
    assert idx[:4] == [0, 13, 25, 38]
    assert len(idx) == 8

## 원본이 목표보다 느리면 모든 프레임을 사용
def test_sample_slow_source():
    idx, _ = sample_indices(5, 1, 2)
    assert idx == [0, 1, 2, 3, 4]

@pytest.mark.parametrize("n, src, tgt", [(0, 30, 2), (10, 0, 2), (10, 30, 0)])
def test_sample_invalid(n, src, tgt):
    with pytest.raises(ValueError):
        sample_indices(n, src, tgt)

# 면적 A(t)

def test_area_empty():
    assert union_area_pct([]) == 0.0

def test_area_single():
    assert union_area_pct([(0.5, 0.5, 0.5, 0.5)]) == pytest.approx(25.0)

## 같은 박스가 두 번 잡혀도 한 번만 셈
def test_area_duplicate():
    assert union_area_pct([(0.5, 0.5, 0.5, 0.5)] * 2) == pytest.approx(25.0)

## 안 겹치는 두 박스는 더함
def test_area_disjoint():
    assert union_area_pct([(0.1, 0.1, 0.1, 0.1), (0.9, 0.9, 0.1, 0.1)]) == pytest.approx(2.0)

## 절반 겹치면 겹친 부분을 빼고 셈
def test_area_overlap():
    assert union_area_pct([(0.25, 0.5, 0.5, 0.5), (0.5, 0.5, 0.5, 0.5)]) == pytest.approx(37.5)

## 화면 밖으로 나간 부분은 자름
def test_area_clipped():
    assert union_area_pct([(0.0, 0.5, 0.5, 1.0)]) == pytest.approx(25.0)

# 인과적 평활화
## 지난 3개 평균, 처음에는 있는 것만으로 평균
def test_smoother_window3():
    s = CausalSmoother(3)
    assert [s.update(x) for x in [0, 3, 6, 9]] == pytest.approx([0, 1.5, 3, 6])

def test_smoother_window1_identity():
    s = CausalSmoother(1)
    assert [s.update(x) for x in [4, 0, 7]] == [4, 0, 7]

def test_smoother_invalid():
    with pytest.raises(ValueError):
        CausalSmoother(0)

# 이벤트 추출

def run(det, areas, dt = 0.5):
    '''
        0초부터 dt간격으로 넣고, 영상 끝에서 마무리. 끝난 이벤트 목록을 돌려줌
    '''
    events = []
    for i, a in enumerate(areas):
        ev = det.update(i * dt, a)
        if ev:
            events.append(ev)
    ev = det.finish(len(areas) * dt)
    if ev:
        events.append(ev)
    return events

def make(n_on = 2, m_off = 2, thr_on = 1.0, thr_off = None):
    return EventDetector(thr_on = thr_on, n_on = n_on, m_off = m_off, dt = 0.5, thr_off = thr_off)

## 기본: 시작은 연속 구간의 첫 프레임, 끝은 연속으로 사라진 첫 프레임
def test_event_basic():
    (ev, ) = run(make(), [0, 0, 5, 5, 5, 0, 0, 0])
    assert ev.start == 1.0
    assert ev.end == 2.5
    assert ev.duration == 1.5
    assert ev.confirmed_at == 1.5
    assert ev.ended_by == "off"

## 한 프레임만 튀는 오탐은 이벤트가 아님
def test_event_sigle_spike_ignored():
    assert run(make(), [0, 5, 0, 0, 0]) == []

## 한 프레임을 놓쳐도 이벤트가 끊이지 않음
def test_event_short_gap_bridged():
    (ev, ) = run(make(), [5, 5, 0, 5, 5, 0, 0])
    assert (ev.start, ev.end) == (0.0, 2.5)

## M프레임 이상 비면 두 이벤트로 나뉨
def test_event_two_events():
    evs = run(make(), [5, 5, 0, 0, 5, 5, 0, 0])
    assert [(e.start, e.end) for e in evs] == [(0.0, 1.0), (2.0, 3.0)]

## 영상이 끝날 때까지 이어지면 영상 끝에서 닫음
def test_event_open_at_video_end():
    (ev, ) = run(make(), [0, 5, 5, 5])
    assert (ev.start, ev.end, ev.ended_by) == (0.5, 2.0, "video_end")

## 끝나는 중에 영상이 끝나면, 공백이 시작된 시각에서 닫음
def test_event_ending_at_video_end():
    (ev, ) = run(make(m_off = 3), [5, 5, 0, 0])
    assert (ev.start, ev.end, ev.ended_by) == (0.0, 1.0, "video_end")

## 통계: 이벤트 구간의 최대, 평균, 적분, 최고점 시각, 증가 속도
def test_event_stats():
    (ev, ) = run(make(), [2, 4, 0, 6, 0, 0])
    assert ev.max_area == 6
    assert ev.mean_area == pytest.approx(3.0)
    assert ev.area_integral == pytest.approx(6.0)
    assert ev.peak_time == 1.5
    assert ev.growth_rate == pytest.approx(4 / 1.5)

## 히스테리시스: 켜질 때는 2 이상, 꺼질 때는 1 미만이여야 함
def test_event_hysteresis():
    (ev, ) = run(make(thr_on = 2, thr_off = 1), [3, 3, 1.5, 1.5, 0, 0])
    assert (ev.start, ev.end) == (0.0, 2.0)

## 1.5는 켜는 기준(2)에 미치지 못하므로 시작하지 않음
def test_event_below_on_threshold():
    assert run(make(thr_on = 2, thr_off = 1), [1.5, 1.5, 1.5]) == []

## 사전으로 바꿀 수 있어야 함
def test_event_to_dict():
    (ev, ) = run(make(), [5, 5, 0, 0])
    d = ev.to_dict()
    assert d["start"] == 0.0 and d["end"] == 1.0 and "max_area" in d

@pytest.mark.parametrize("kw", [dict(n_on = 0), dict(m_off = 0), dict(thr_on = 1, thr_off = 2)])
def test_event_invalid(kw):
    args = dict(thr_on = 1.0, n_on = 2, m_off = 2, dt = 0.5)
    args.update(kw)
    with pytest.raises(ValueError):
        EventDetector(**args)
