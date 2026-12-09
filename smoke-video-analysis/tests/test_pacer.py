import pytest

from src.pacer import Pacer

class Clock:
    '''가짜 시계: wait하면 그만큼 시간이 감'''
    def __init__(self, t = 1000.0):
        self.t = t
    def __call__(self):
        return self.t
    def wait(self, s):
        self.t += s

def make(delay = 6.0, max_len = 360):
    clock, out = Clock(), []
    p = Pacer(lambda frame, t: out.append((clock.t, t)), now = clock, delay = delay, max_len = max_len)
    return p, clock, out

def burst(p, t0, n = 150, fps = 30):
    '''조각 하나(5초, 150장)가 한꺼번에 들어옴'''
    for i in range(n):
        p.put(None, t0 + i / fps)

def drain(p, clock, until):
    '''가짜 시계가 until이 될 때까지 돌림'''
    while clock.t < until:
        if not p.q:                                                      # 비었으면 실제로 기다리지 않고 시계만
            clock.t += 0.5
            continue
        p.step(clock.wait)

# 몰려 온 조각을 원본 간격(1/30초)대로 내보냄. 처음은 가장 최근 프레임이 온 때 + delay 기준
def test_paces_burst():
    p, clock, out = make()
    burst(p, 500.0)                                                      # 마지막 프레임 시각 504.967, 받은 시각 1000
    drain(p, clock, 1012)
    assert len(out) == 150
    assert out[0][0] == pytest.approx(500.0 + (1000 - (500 + 149 / 30)) + 6)  # 원본 + 최소 지연 + 6초
    gaps = [b[0] - a[0] for a, b in zip(out, out[1:])]
    assert all(g == pytest.approx(1 / 30, abs = 1e-6) for g in gaps)     # 고른 간격

# 5초 뒤 다음 조각이 오면 끊김 없이 이어짐
def test_next_segment_continues():
    p, clock, out = make()
    burst(p, 500.0)
    drain(p, clock, 1005)
    burst(p, 505.0)                                                      # 다음 조각, 같은 지연으로 도착
    drain(p, clock, 1020)
    assert len(out) == 300
    assert out[150][0] - out[149][0] == pytest.approx(1 / 30, abs = 1e-6)  # 조각 경계에서도 이어짐

# 연결 직후 밀린 조각(15초)은 바로 넘기고, 그다음부터 고르게
def test_catch_up_backlog():
    p, clock, out = make(max_len = 500)
    burst(p, 485.0, n = 450)                                             # 15초어치가 한꺼번에
    drain(p, clock, 1010)
    assert out[0][0] == 1000.0                                           # 기다리지 않고 바로
    late = [o for o in out if o[0] == 1000.0]
    assert 200 < len(late) < 300                                         # 이미 지난 프레임은 몰아서 넘어감
    assert out[-1][0] == pytest.approx(1006.0, abs = 0.01)               # 가장 최근 프레임은 delay 뒤

# 다시 연결해 지연이 늘면, window(30초)가 지난 뒤 새 지연에 맞춰 다시 고르게
def test_lag_increase_follows():
    p, clock, out = make()
    burst(p, 500.0)
    drain(p, clock, 1010)
    clock.t = 1100.0                                                     # 90초 뒤, 지연이 5초 늘어 도착
    burst(p, 595.0)
    n = len(out)
    drain(p, clock, 1120)
    assert out[n][0] > 1100.5                                            # 바로 몰아내지 않고 기다림

# 버퍼가 차면 오래된 프레임을 버림
def test_drops_oldest():
    p, clock, out = make(max_len = 10)
    burst(p, 500.0, n = 15)
    drain(p, clock, 1010)
    assert p.dropped == 5 and out[0][1] == 500.0 + 5 / 30