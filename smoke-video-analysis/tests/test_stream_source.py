from src.stream_source import LatestFrame, read_loop, sample_latest

class Clock:
    '''
        가짜 시계: sleep하면 시간만 앞으로 감
    '''
    def __init__(self):
        self.t = 0.0
    def now(self):
        return self.t
    def sleep(self, s):
        self.t += s

class FakeCap:
    '''
        frames를 차례로 내주고 다 쓰면 끊김
    '''
    def __init__(self, frames, opened = True):
        self.frames, self.opened, self.released = list(frames), opened, False
    def isOpened(self):
        return self.opened
    def read(self):
        return (True, self.frames.pop(0)) if self.frames else (False, None)
    def release(self):
        self.released = True

# 최신 한 장만 남고, 이미 꺼낸 번호 뒤에 새 것이 없으면 None
def test_latest_frame_keeps_newest():
    lf = LatestFrame()
    assert lf.get_new(0) is None
    lf.put("a", 1.0)
    lf.put("b", 2.0)
    assert lf.get_new(0) == (2, 2.0, "b")
    assert lf.get_new(2) is None

# 끊기면 다시 연결해서 계속 읽음
def test_read_loop_reconnects():
    caps = [FakeCap([], opened = False), FakeCap(["f1", "f2"]), FakeCap(["f3"])]
    lf, clock, got = LatestFrame(), Clock(), []
    orig_put = lf.put
    def put(frame, stamp):
        got.append(frame)
        orig_put(frame, stamp)
    lf.put = put
    read_loop(lambda: caps.pop(0) if caps else None, lf, stop = lambda: not caps and len(got) >= 3, now = clock.now, sleep = clock.sleep, retry = 2.0)
    assert got == ["f1", "f2", "f3"]

# 2fps면 0.5초마다 하나씩, 새 프레임만 내보냄
def test_sample_latest_rate():
    lf, clock = LatestFrame(), Clock()
    lf.put(-1, 0.0)
    out = []
    def stop():
        return len(out) >= 3
    frames = iter(range(100))
    def sleep(s):
        clock.sleep(s)
        lf.put(next(frames), clock.now())
    for t, f in sample_latest(lf, fps = 2, now = clock.now, sleep = sleep, stop = stop):
        out.append((t, f))
    assert [t for t, _ in out] == [0.0, 0.5, 1.0]
    assert len({f for _, f in out}) == 3

# 새 프레임이 max_wait보다 오래 없으면 (시각, None)으로 끊임을 알림
def test_sample_latest_gap_signal():
    lf, clock = LatestFrame(), Clock()
    lf.put("only", 0.0)
    out = []
    for t, f in sample_latest(lf, fps = 2, now = clock.now, sleep = clock.sleep, stop = lambda: len(out) >= 2, max_wait = 3.0):
        out.append((t, f))
    assert out[0] == (0.0, "only")
    assert out[1][1] is None and out[1][0] > 3.0

# 처리가 느려 밀려도 몰아서 따라잡지 않음
def test_sample_latest_no_burst_after_slow_frame():
    lf, clock = LatestFrame(), Clock()
    lf.put(-1, 0.0)
    frames = iter(range(100))
    def sleep(s):
        clock.sleep(s)
        lf.put(next(frames), clock.now())
    out = []
    for t, f in sample_latest(lf, fps = 2, now = clock.now, sleep = sleep, stop = lambda: len(out) > 5):
        out.append(t)
        if len(out) == 1:
            clock.sleep(1.5)
    gaps = [b - a for a, b in zip(out[1:], out[2:])]
    assert all(g >= 0.5 - 1e-9 for g in gaps)

class StampCap(FakeCap):
    '''
        원본 시각을 가진 가짜 연결: frames = [(프레임, 원본 시각)], 프레임 하나 읽을 때 시계가 dt만큼 감
    '''
    def __init__(self, frames, clock, refresh_t = None, dt = 1/ 30):
        super().__init__(frames)
        self.clock, self.refresh_t, self.dt = clock, refresh_t, dt
        self.t_src = None
    def read(self):
        if not self.frames:
            return False, None
        self.clock.sleep(self.dt)                        
        frame, self.t_src = self.frames.pop(0)
        return True, frame
    def stamp(self, recv_now):
        return self.t_src

# 모든 프레임이 원본 시각과 함께 on_frame으로 넘어가고, latest에도 원본 시각이 들어감
def test_read_loop_on_frame_and_stamp():
    clock, lf, seen = Clock(), LatestFrame(), []
    caps = [StampCap([("a", 100.0), ("b", 100.5)], clock)]
    read_loop(lambda: caps.pop(0) if caps else None, lf, stop = lambda: len(seen) >= 2, now = clock.now,
              sleep = clock.sleep, on_frame = lambda f, t: seen.append((f, t)))
    assert seen == [("a", 100.0), ("b", 100.5)]
    assert lf.get_new(0)[1:] == (100.5, "b")

# 갱신 시각이 되면 쉬지 않고 새 연결로 바꾸고, 새 연결이 다시 준 지난 구간은 건너뜀 (시각이 뒤로 가지 않음)
def test_read_loop_refresh_without_gap():
    clock, lf, seen, opened = Clock(), LatestFrame(), [], []
    old = [(f"o{i}", 100 + i) for i in range(10)]            # 원본 100~109초
    new = [(f"n{i}", 95 + i) for i in range(20)]             # 새 연결은 15초 앞(95초)부터 다시 줌
    caps = [StampCap(old, clock, refresh_t = 5.0, dt = 1.0), StampCap(new, clock, dt = 0.4)]
    def open_cap():
        opened.append(clock.now())
        clock.sleep(4.0)                                     # 주소 얻기 + 열기 4초
        return caps.pop(0) if caps else None
    read_loop(open_cap, lf, stop = lambda: len(seen) >= 12, now = clock.now, sleep = clock.sleep, retry = 2.0,
              on_frame = lambda f, t: seen.append((clock.now(), t)))
    times = [t for _, t in seen]
    assert times == sorted(times) and len(set(times)) == len(times)   # 원본 시각이 계속 늘어남
    assert opened == [0.0, 5.0]                              # 갱신 시각(5초)에 바로 다시 엶 (retry 2초 쉬지 않음)
    wall = [w for w, _ in seen]
    assert max(b - a for a, b in zip(wall, wall[1:])) < 10   # 갱신 중 빈틈 < max_gap(10초)

# 끊김 알림 시각도 원본 시각 기준 (받은 시각과 섞이지 않게)
def test_sample_latest_gap_uses_source_time():
    lf, clock = LatestFrame(), Clock()
    clock.t = 1000.0                                         # 작업자 시계
    lf.put("only", 970.0)                                    # 원본 시각은 30초 늦음
    out = []
    for t, f in sample_latest(lf, fps = 2, now = clock.now, sleep = clock.sleep, stop = lambda: len(out) >= 2,
                              max_wait = 3.0):
        out.append((t, f))
    assert out[0] == (970.0, "only")
    assert out[1][1] is None and 973.0 < out[1][0] < 975.0