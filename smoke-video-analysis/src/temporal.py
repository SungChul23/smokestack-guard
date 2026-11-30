'''
- 시간 처리: 프레임별 박스 -> 면적 A(t) -> 평활화 -> 연기 이벤트
- Detection 모델은 사진 한 장씩만 보고, 앞 프레임을 기억하지 않는다.
  그래서 출력은 "프레임마다 박스 목록"일 뿐이고, "언제 시작해 언제 끝났는가"는 따로 계산
'''
import math
from collections import deque
from dataclasses import asdict, dataclass

# 프레임 샘플링

def sample_indices(n_frames, src_fps, target_fps):
    '''
        원본 영상에서 target_fps 간격으로 고를 프레임 번호와 그 시각
    '''
    if n_frames < 1 or src_fps <= 0 or target_fps <= 0:
        raise ValueError("프레임 수와 fps는 양수여야 함")
    if src_fps <= target_fps:
        idx = list(range(n_frames))
    else:
        idx, k = [], 0
        while True:
            i = math.floor(k / target_fps * src_fps + 0.5)
            if i >= n_frames:
                break
            idx.append(i)
            k += 1
    return idx, [i / src_fps for i in idx]

# 면적 A(t)

def union_area_pct(boxes):
    '''
        YOLO 정규화 박스 목록이 화면에서 차지하는 비율
        겹친 부분은 한 번만 셈. 화면 밖 부분은 잘라냄
    '''
    rects = []
    for cx, cy, w, h in boxes:
        x0, x1 = max(cx - w / 2, 0.0), min(cx + w / 2, 1.0)
        y0, y1 = max(cy - h / 2, 0.0), min(cy + h / 2, 1.0)
        if x1 > x0 and y1 > y0:
            rects.append((x0, y0, x1, y1))
    xs = sorted({x for r in rects for x in (r[0], r[2])})
    total = 0.0
    for xa, xb in zip(xs, xs[1:]):
        spans = sorted((r[1], r[3]) for r in rects if r[0] <= xa and r[2] >= xb)
        covered, end = 0.0, -1.0
        for ya, yb in spans:
            if yb <= end:
                continue
            covered += yb - max(ya, end)
            end = yb
        total += (xb - xa) * covered
    return total * 100

# 인과적 평활화

class CausalSmoother:
    '''
        지난 window개 값의 평균. 미래 프레임을 보지 않으므로 실시간에도 쓸 수 있음
    '''
    def __init__(self, window):
        if window < 1:
            raise ValueError("window는 1 이상이어야 함")
        self.buf = deque(maxlen = window)

    def update(self, x):
        self.buf.append(x)
        return sum(self.buf) / len(self.buf)

# 이벤트 추출

@dataclass
class Event:
    start: float            # 시작 시각(초): N프레임 연속 구간의 첫 프레임
    end: float              # 끝 시각(초): M프레임 연속 공백의 첫 프레임 (영상 끝이면 영상 끝 시각)
    duration: float         # end - start
    confirmed_at: float     # 시작이 확정된 시각. 실시간이면 이때 알림이 나감
    ended_by: str           # "off"(연기 사라짐) / "video_end"(영상이 먼저 끝남)
    max_area: float         # 최대 면적(%)
    mean_area: float        # 평균 면적(%), 이벤트 안의 공백 프레임 포함
    area_integral: float    # 면적 x 시간(% x 초). 총 배출량의 대략적인 지표
    peak_time: float        # 최대 면적 시각(초)
    growth_rate: float      # 시작부터 최고점까지 증가 속도(%/초)

    def to_dict(self):
        return asdict(self)

class EventDetector:
    '''
        한 프레임씩 받아 연기 이벤트를 찾는 상태 기계
    '''
    def __init__(self, thr_on, n_on, m_off, dt, thr_off = None):
        thr_off = thr_on if thr_off is None else thr_off
        if n_on < 1 or m_off < 1:
            raise ValueError("n_on, m_off는 1 이상이어야 한다")
        if thr_off > thr_on:
            raise ValueError("thr_off는 thr_on보다 클 수 없다")
        self.thr_on, self.thr_off, self.n_on, self.m_off, self.dt = thr_on, thr_off, n_on, m_off, dt
        self._reset()

    def _reset(self):
        self.active = False
        self.pending = []
        self.frames = []
        self.below = 0
        self.confirmed_at = None

    def update(self, t, a):
        '''
            시각 t의 면적 a를 넣음. 이벤트가 끝나면 Event, 아니면 None
        '''
        if not self.active:
            if a >= self.thr_on:
                self.pending.append((t, a))
                if len(self.pending) >= self.n_on:
                    self.active, self.frames, self.confirmed_at = True, self.pending, t
                    self.pending, self.below = [], 0
            else:
                self.pending = []
            return None

        self.frames.append((t, a))
        if a < self.thr_off:
            self.below += 1
            if self.below >= self.m_off:
                end = self.frames[-self.m_off][0]
                ev = self._make(self.frames[:-self.m_off], end, "off")

                self._reset()
                return ev 
        else:
            self.below = 0
        return None

    def finish(self, t_end):
        '''
            영상이 끝났을 때 진행 중인 이벤트를 닫음. 없으면 None
        '''
        if not self.active:
            return None
        frames = self.frames[:len(self.frames) - self.below]
        end = self.frames[-self.below][0] if self.below else t_end
        ev = self._make(frames, end, "video_end")
        self._reset()
        return ev

    def _make(self, frames, end, ended_by):
        start = frames[0][0]
        areas = [a for _, a in frames]
        peak_t, peak_a = max(frames, key = lambda f: f[1])
        growth = (peak_a - areas[0]) / (peak_t - start) if peak_t > start else 0.0
        return Event(start = start, end = end, duration = end - start, confirmed_at = self.confirmed_at,
                     ended_by = ended_by, max_area = peak_a, mean_area = sum(areas) / len(areas), 
                     area_integral = sum(areas) * self.dt, peak_time = peak_t, growth_rate = growth)
    