'''
- 영상 분석의 중심 흐름: (시각, 프레임) -> 검출 -> 면적 -> 이벤트
- analyze_iter: 프레임 하나를 처리할 때마다 기록을 바로 내보냄
- analyze: analyze_iter를 끝까지 모아 목록으로 돌려줌
'''
from bisect import bisect_right
from src.temporal import CausalSmoother, EventDetector, union_area_pct

def _parse(out):
    '''
        detect 결과를 박스, 면적 %, 폴리곤, 최고 신뢰도 로 통일
    '''
    if isinstance(out, dict):
        boxes = [tuple(b[:4]) for b in out.get("boxes", [])]
        area = out["area"] if "area" in out else union_area_pct(boxes)
        conf = out.get("conf") or []
        return boxes, area, out.get("polys", []), (max(conf) if conf else None)
    boxes = [tuple(b[:4]) for b in out]
    return boxes, union_area_pct(boxes), [], None

def analyze_iter(frames, detect, dt, thr_on, n_on, m_off, thr_off = None, window = 1, max_gap = None):
    '''
        frames: 시각 초, 프레임 반복자. 프레임이 None 이면 끊김 표시
        내보내는 기록 (종류, 이벤트 번호, 내용)
            "frame", n, 프레임 기록: 매 프레임
            "confirmed", n, 정보: 이벤트 시작이 확정된 순간
            "ended", n, Event: 이벤트가 끝난 순간
    ''' 
    def new_detector():
        return EventDetector(thr_on = thr_on, n_on = n_on, m_off = m_off, dt = dt, thr_off = thr_off)

    det, smoother = new_detector(), CausalSmoother(window)
    n_event, last_t = 0, None
    for t, frame in frames:
        gap = frame is None or (max_gap is not None and last_t is not None and t - last_t > max_gap)
        if gap and last_t is not None:
            ev = det.finish(last_t + dt)
            if ev:
                ev.ended_by = "gap"
                yield ("ended", n_event, ev)
            det, last_t = new_detector(), None

        if frame is None:
            continue

        boxes, area, polys, conf_max = _parse(detect(frame))
        was_active = det.active
        ev = det.update(t, area)
        row = {"t": t, "n_boxes": len(boxes), "area": area, "area_smooth": smoother.update(area), 
               "active": det.active, "conf_max": conf_max, "boxes": boxes, "polys": polys}
        if not was_active and det.active:
            n_event += 1
            yield ("confirmed", n_event, {"t": t, "start": det.frames[0][0], "area": area, "n_boxes": len(boxes), "conf_max": conf_max})
        yield ("frame", n_event if det.active else None, row)
        if ev:
            yield ("ended", n_event, ev)
        last_t = t

    if last_t is not None:
        ev = det.finish(last_t + dt)
        if ev:
            yield ("ended", n_event, ev)

def analyze(frames, detect, dt, thr_on, n_on, m_off, thr_off = None, window = 1):
    '''
        파일 분석용: analyze_iter를끝까지 모음. 
    '''
    rows, events = [], []
    for kind, _, item in analyze_iter(frames, detect, dt, thr_on, n_on, m_off, thr_off, window):
        if kind == "frame":
            rows.append(item)
        elif kind == "ended":
            events.append(item)
    return rows, events

def latest_row_index(row_times, t):
    '''
        원본 프레임 시각 t에 보여 줄 결과 번호 = t 이하인 가장 마지막 분석 시각
        분석은 띄엄띄엄 하고 , 오버레이 영상은 원래 속도로 만듦
    '''
    return max(bisect_right(row_times, t + 1e-9) - 1, 0)