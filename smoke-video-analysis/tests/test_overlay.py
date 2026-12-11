from datetime import datetime, timezone

import cv2
import numpy as np

from src.live_records import event_confirmed
from src.overlay import box_px, draw, layout, poly_px, snapshot_jpeg, status_text, upload_snapshot

T0 = datetime(2026, 12, 7, 9, 45, 38, tzinfo = timezone.utc).timestamp()     # 한국 시간 18:45:38
SIZE = (1280, 720)
STATUS = {"model": "S07", "fps": 2, "frame_t": T0, "lag": 31.6, "time_source": "stream"}
RESULT = {"t": T0 - 0.3, "active": True, "boxes": [(0.5, 0.5, 0.2, 0.1)],
          "polys": [[(0.45, 0.45), (0.55, 0.45), (0.5, 0.55)]]}

# 0~1 좌표 -> 720p 픽셀, 화면 밖은 가장자리로
def test_box_and_poly_px():
    assert box_px((0.5, 0.5, 0.2, 0.1), SIZE) == ((512, 324), (768, 396))
    assert box_px((0.98, 0.02, 0.1, 0.1), SIZE) == ((1190, 0), (1279, 50))
    assert poly_px([(0.0, 0.0), (0.5, 0.25), (1.0, 1.0)], SIZE) == [(0, 0), (640, 180), (1280, 720)]

# 상태 줄: 모델, 분석 주기, 카메라 시각(KST), 지연, 박스 갱신 주기
def test_status_text():
    s = status_text(STATUS)
    assert s == "LIVE | S07 | analysis 2fps | 2026-12-07 18:45:38 KST | delay ~32s | boxes update every 0.5s"
    assert "(approx)" in status_text({**STATUS, "time_source": "receive"})
    assert "delay ?" in status_text({**STATUS, "lag": None})

# 경보 중이면 빨간 테두리·빨간 점, 박스·마스크 좌표가 들어감
def test_layout_alarm():
    lay = layout(RESULT, STATUS, SIZE)
    assert lay["alarm"] is True and lay["dot"] == (0, 0, 255)
    assert lay["boxes"] == [((512, 324), (768, 396))] and len(lay["polys"]) == 1
    calm = layout({**RESULT, "active": False}, STATUS, SIZE)
    assert calm["alarm"] is False and calm["dot"] == (0, 200, 0) and calm["boxes"]

# 결과가 2초보다 오래되면(분석 멈춤) 마스크·박스를 그리지 않고 경보 테두리도 끔
def test_layout_stale():
    lay = layout({**RESULT, "t": T0 - 2.5}, STATUS, SIZE)
    assert lay["boxes"] == [] and lay["polys"] == [] and lay["alarm"] is False
    assert layout(None, STATUS, SIZE)["boxes"] == []

# 그리기: 원본은 그대로, 마스크 안은 붉어지고, 경보면 가장자리가 빨강
def test_draw():
    frame = np.full((720, 1280, 3), 100, dtype = np.uint8)
    out = draw(frame, layout(RESULT, STATUS, SIZE))
    assert (frame == 100).all()                                         # 원본은 안 바뀜
    b, g, r = out[370, 640]                                             # 마스크 안 (0.5, 0.514)
    assert r > 100 and g < 100
    assert tuple(out[400, 2]) == (0, 0, 255)                             # 왼쪽 가장자리 테두리
    calm = draw(frame, layout({**RESULT, "active": False}, STATUS, SIZE))
    assert tuple(calm[400, 2]) == (100, 100, 100)                        # 경보 아니면 테두리 없음

class FakeUploader:
    def __init__(self):
        self.calls = []

    def put_bytes(self, key, data, content_type):
        self.calls.append((key, data, content_type))
        return True

# 경보 사진: 720p JPEG(품질 80), 경로가 이벤트 기록의 snapshot과 같음
def test_snapshot_upload():
    big = np.zeros((1080, 1920, 3), dtype = np.uint8)
    jpg = snapshot_jpeg(big)
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    assert jpg[:2] == b"\xff\xd8" and img.shape == (720, 1280, 3)
    run = "lab-pc-20261207T013353Z"
    rec = event_confirmed(run, 3, {"t": T0, "start": T0 - 1, "area": 1.0, "n_boxes": 1, "conf_max": 0.5}, "stream",
                          {"name": "S07", "conf": 0.15}, {"fps": 2, "n_on": 3, "m_off": 4})
    up = FakeUploader()
    key = upload_snapshot(up, rec["event_id"], big)
    assert key == rec["snapshot"] == f"snapshots/{run}_3.jpg"
    assert up.calls[0][0] == key and up.calls[0][2] == "image/jpeg"

# 경고 사진: key를 주면 그 경로로 올림
def test_snapshot_upload_key():
    up = FakeUploader()
    frame = np.zeros((720, 1280, 3), dtype = np.uint8)
    key = upload_snapshot(up, "lab-pc-20261207T013353Z#3", frame, key = "snapshots/lab-pc-20261207T013353Z_3_alert.jpg")
    assert key == "snapshots/lab-pc-20261207T013353Z_3_alert.jpg"
    assert up.calls[0][0] == key and up.calls[0][2] == "image/jpeg"