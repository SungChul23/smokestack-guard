from src.ls_export import task_file, latest_annotation, rect_to_yolo, task_status

def rect(x, y, w, h):
    return {"type": "rectanglelabels", "value": {"x": x, "y": y, "width": w, "height": h, "rotation": 0, "rectanglelabels": ["smoke"]}}

EXCLUDE = {"type": "choices", "value": {"choices": ["exclude"]}}

# 업로드할 때 붙은 접두어를 때고 원래 파일 이름만 남김
def test_task_file_strips_upload_prefix():
    t = {"data": {"image": "/data/upload/6/63a0493e-kofa1__2023-12-30__XWFsl_5GHDo__00320.jpg"}}
    assert task_file(t) == "kofa1__2023-12-30__XWFsl_5GHDo__00320.jpg"

# 두 번 제출된 작업은 가장 나중에 저장한 결과를 씀
def test_latest_annotation_picks_newest():
    t = {"annotations": [
        {"updated_at": "2026-12-04T04:58:44", "was_cancelled": False, "result": [rect(0, 0, 10, 10)]},
        {"updated_at": "2026-12-04T04:58:48", "was_cancelled": False, "result": []}
    ]}
    assert latest_annotation(t)["result"] == []

# 건너뛴 결과만 있으면 라벨이 없는 것으로 봄
# 건너뛴(취소된) 결과만 있으면 라벨이 없는 것으로 봄
def test_latest_annotation_ignores_cancelled():
    t = {"annotations": [{"updated_at": "2026-12-04T05:00:00", "was_cancelled": True, "result": []}]}
    assert latest_annotation(t) is None

# Label Studio 좌표(왼쪽 위, % 단위)를 YOLO 좌표(중심, 0~1)로 바꿈
def test_rect_to_yolo_center_and_scale():
    cx, cy, w, h = rect_to_yolo(rect(10, 20, 30, 40)["value"])
    assert (round(cx, 6), round(cy, 6), round(w, 6), round(h, 6)) == (0.25, 0.4, 0.3, 0.4)

# 이미지 밖으로 조금 나간 상자는 이미지 안으로 잘라냄
def test_rect_to_yolo_clips_to_image():
    cx, cy, w, h = rect_to_yolo(rect(90, -5, 20, 15)["value"])
    assert (round(cx, 6), round(cy, 6), round(w, 6), round(h, 6)) == (0.95, 0.05, 0.1, 0.1)

# 제외 표시가 있으면 상자가 있어도 제외하고, 상자가 있으면 양성, 없으면 음성
def test_task_status():
    assert task_status([rect(0, 0, 10, 10), EXCLUDE]) == "exclude"
    assert task_status([rect(0, 0, 10, 10)]) == "pos"
    assert task_status([]) == "neg"