'''
- 영상 분석의 중심 흐름: (시각, 프레임) -> 검출 -> 면적 -> 이벤트
'''
from src.temporal import CausalSmoother, EventDetector, union_area_pct

def analyze(frames, detect, dt, thr_on, n_on, m_off, thr_off = None, window = 1):
    '''
        frames: (시각, 초, 프레임) 반복자.
        detect: 프레임 -> 정규화 박스 (cx, cy, w, h) 목록
        반환: (프레임별 기록 목록, Event 목록)
    '''
    det = EventDetector(thr_on = thr_on, n_on = n_on, m_off = m_off, dt = dt, thr_off = thr_off)
    smoother = CausalSmoother(window)
    rows, events, last_t = [], [], None
    for t, frame in frames:
        boxes = [tuple(b[:4]) for b in detect(frame)]
        area = union_area_pct(boxes)
        ev = det.update(t, area)
        if ev:
            events.append(ev)
        rows.append({"t": t, "n_boxes": len(boxes), "area": area,
                     "area_smooth": smoother.update(area),
                     "active": det.active,
                     "boxes": boxes})
        last_t = t
    if last_t is not None:
        ev = det.finish(last_t + dt)
        if ev:
            events.append(ev)
    return rows, events