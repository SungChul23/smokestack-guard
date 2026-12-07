'''
- 영상 분석의 중심 흐름: (시각, 프레임) -> 검출 -> 면적 -> 이벤트
'''
from src.temporal import CausalSmoother, EventDetector, union_area_pct
from bisect import bisect_right

def analyze(frames, detect, dt, thr_on, n_on, m_off, thr_off = None, window = 1):
    '''
        frames: (시각, 초, 프레임) 반복자.
        detect: 프레임 -> 정규화 박스 (cx, cy, w, h) 목록
        반환: (프레임별 기록 목록, Event 목록)
        detect: 프레임 -> 정규화 박스 (cx, cy, w, h) 목록, 또는 seg면 {"boxes", "area"(%), "polys"(0~1 좌표)}
    '''
    det = EventDetector(thr_on = thr_on, n_on = n_on, m_off = m_off, dt = dt, thr_off = thr_off)
    smoother = CausalSmoother(window)
    rows, events, last_t = [], [], None
    for t, frame in frames:
        out = detect(frame)
        if isinstance(out, dict):           # seg: 박스 + 마스크 넓이 + 폴리곤
            boxes = [tuple(b[:4]) for b in out["boxes"]]
            area, polys = out["area"], out["polys"]
        else:                               # detect: 박스만. 넓이는 박스 합집합
            boxes = [tuple(b[:4]) for b in out]
            area, polys = union_area_pct(boxes), []
        ev = det.update(t, area)
        if ev:
            events.append(ev)
        rows.append({"t": t, "n_boxes": len(boxes), "area": area,
                     "area_smooth": smoother.update(area),
                     "active": det.active,
                     "boxes": boxes,
                     "polys": polys})
        last_t = t
    if last_t is not None:
        ev = det.finish(last_t + dt)
        if ev:
            events.append(ev)
    return rows, events

def latest_row_index(row_times, t):
    '''
        원본 프레임 시각 t에 보여 줄 분석 결과 번호 = t 이하인 가장 마지막 분석 시각
        분석은 띄엄띄엄하고, 오버레이 영상은 원래 속도로 만들기 위함
    '''
    return max(bisect_right(row_times, t + 1e-9) - 1, 0)