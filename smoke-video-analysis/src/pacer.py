'''
- 몰려 오는 프레임을 원본 시각 간격대로 고르게 내보내는 자연 버퍼
- 프레임마다 원본 시각 + 최소 지연 + delay에 내보냄
- 버퍼가 차면 오래된 프레임을 버림
'''
import threading
from collections import deque

class Pacer:
    '''
        put(frame, t): 수신 스레드가 넣음
        run(stop, wait): 전용 스레드, 제 시각이 되면 emit(frame, t)
    '''
    def __init__(self, emit, now, delay = 6.0, max_len = 360, window = 30.0):
        self.emit, self.now, self.delay, self.window = emit, now, delay, window
        self.q = deque(maxlen = max_len)  
        self.lags = deque()
        self.min_lag = None
        self.cv = threading.Condition()
        self.dropped = 0

    def put(self, frame, t):
        now = self.now()
        with self.cv:
            self.lags.append((now, now - t))
            while now - self.lags[0][0] > self.window:
                self.lags.popleft()
            self.min_lag = min(lag for _, lag in self.lags)
            if len(self.q) == self.q.maxlen:
                self.dropped += 1
            self.q.append((t, frame))
            self.cv.notify()

    def step(self, wait):
        '''
            가장 오래된 프레임이 제 시각에 됐으면 내보냄, 아니면 좀 더 기다림
            0.5초 동안 프레임이 없으면 False
        '''
        with self.cv:
            if not self.q:
                self.cv.wait(0.5)
                if not self.q:
                    return False
            t, frame = self.q[0]
            due = t + self.min_lag + self.delay
            now = self.now()
            if due <= now:
                self.q.popleft()
        if due > now:
            wait(min(due - now, 0.1))
            return True
        self.emit(frame, t)
        return True

    def run(self, stop, wait):
        '''
            stop()이 참이 될 때까지 계속 내보냄
        '''
        while not stop():
            self.step(wait)
