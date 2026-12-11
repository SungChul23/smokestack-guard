'''
- 송출 영상의 모든 프레임에 최신 분석 결과를 그림
    - layout: 무엇을 어디에 그릴지 계산
    - draw: layout대로 opencv로 그림
- 분석은 0.5초마다, 프레임에는 마지막 결과를 그대로 그림
- 결과가 2초보다 오래되면 마스크를 그리지 않음
- 경보 사진: 확정 순간 그린 프레임을 720p jpeg으로 snapshots/<event_file>.jpg에 올림
'''
from datetime import datetime, timedelta, timezone
from src.live_records import snapshot_key

KST = timezone(timedelta(hours = 9))
STALE_S = 2.0
RED = (0, 0, 255)
GREEN = (0, 200, 0)
WHITE = (255, 255, 255)

def box_px(box, siez):
    '''
        0~1 박스(cx, cy, w, h) -> 픽셀 ((x0, y0), (x1, y1)), 화면 밖은 가장자리로 자름
    '''
    cx, cy, bw, bh = box[:4]                    # 중심, 너비, 높이 
    W, H = siez                                           # 화면 너비, 높이
    x0 = min(max(int(round((cx - bw / 2) * W)), 0), W - 1)     # 왼쪽
    y0 = min(max(int(round((cy - bh / 2) * H)), 0), H - 1)     # 위
    x1 = min(max(int(round((cx + bw / 2) * W)), 0), W - 1)     # 오른쪽
    y1 = min(max(int(round((cy + bh / 2) * H)), 0), H - 1)     # 아래
    return (x0, y0), (x1, y1)

def poly_px(poly, size):
    '''
        0~1 외곽선 [(x, y),...] -> 픽셀 [(x, y), ...]
    '''
    W, H = size
    return [(int(round(x * W)), int(round(y * H))) for x, y in poly]    # 비율 x 화면 크기

def status_text(status):
    '''
        상태 줄 글자 status: {"model", "fps", "frame_t"(원본 시각), "lag"(초 또는 None), "time_source"}
    '''
    when = datetime.fromtimestamp(status["frame_t"], KST).strftime("%Y-%m-%d %H:%M:%S KST")
    if status["time_source"] != "stream":
        when += " (approx)"
    lag = "?" if status["lag"] is None else f"~{round(status['lag'])}s"
    period = 1 / status["fps"]
    return (f"LIVE | {status['model']} | analysis {status['fps']:g}fps | {when} | delay {lag}"
            f" | boxes update every {period:g}s")

def layout(result, status, size):
    '''
        result: 마지막 분석 기록 또는 None
        status: status_text와 같음. frame_t = 지금 그릴 프레임의 원본 시각
    '''
    fresh = result is not None and status["frame_t"] - result["t"] <= STALE_S
    alarm = fresh and bool(result["active"])
    return {"boxes": [box_px(b, size) for b in result["boxes"]] if fresh else [],
            "polys": [poly_px(p, size) for p in result["polys"]] if fresh else [],
            "alarm": alarm,
            "dot": RED if alarm else GREEN,                 
            "text": status_text(status)}

def draw(frame, lay, alpha = 0.35):
    '''
        layout 결과를프레임에 그린 새 프레임을 돌려줌
    '''
    import cv2
    import numpy as np
    out = frame.copy()
    if lay["polys"]:
        layer = out.copy()
        for poly in lay["polys"]:
            if len(poly) >= 3:
                cv2.fillPoly(layer, [np.array(poly, dtype = np.int32)], RED)
        out = cv2.addWeighted(layer, alpha, out, 1 - alpha, 0)
    for p0, p1 in lay["boxes"]:
        cv2.rectangle(out, p0, p1, RED, 2)
    h, w = out.shape[:2]
    cv2.rectangle(out, (0, 0), (w, 34), (0, 0, 0), -1)
    cv2.circle(out, (17, 17), 8, lay["dot"], -1)
    cv2.putText(out, lay["text"], (34, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.55, WHITE, 1, cv2.LINE_AA)
    if lay["alarm"]:
        cv2.rectangle(out, (0, 0), (w - 1, h - 1), RED, 8)
    return out

def snapshot_jpeg(frame, size = (1280, 720), quality = 80):
    '''
        그린 프레임 -> 720p JPEG 바이트
    '''
    import cv2
    if (frame.shape[1], frame.shape[0]) != size:
        frame = cv2.resize(frame, size, interpolation = cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG 만들기 실패")
    return buf.tobytes()

def upload_snapshot(uploader, eid, draw_frame, key = None):
    '''
        경로 사진을 올리고 올린 경보를 돌려줌
        key가 없으면 이벤트 기록의 snapshot 경로, 있으면 그 경로
    '''
    key = key or snapshot_key(eid)
    uploader.put_bytes(key, snapshot_jpeg(draw_frame), "image/jpeg")
    return key