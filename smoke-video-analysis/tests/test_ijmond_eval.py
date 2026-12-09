import pytest
from src.ijmond_eval import boxes_by_image, camera_of, clip_box, merge_boxes, to_yolo

# 박스는 모두 (x1, y1, x2, y2) 픽셀 좌표(왼쪽 위, 오른쪽 아래)

# 카메라
## 파일명 앞부분으로 카메라를 구분 (카메라별로 점수를 따로 집계)
def test_camera_of_three_cameras_and_unknown():
    assert camera_of("kooks_2__2024-08-28T10-06-56Z_frame_1743_jpg.rf.abc.jpg") == "kooks_2"
    assert camera_of("kooks_1__2024-03-18T12-07-47Z-frame_3421_jpg.rf.abc.jpg") == "kooks_1"
    assert camera_of("hoogovens_6_7__2024-11-03T07-38-21Z_frame_927_jpg.rf.abc.jpg") == "hoogovens_6_7"
    assert camera_of("other_9__x.jpg") == "unknown"

# 겹치는 박스 합치기
## 서로 떨어져 있다면 그대로 둔다
def test_merge_boxes_keeps_separate_boxes():
    boxes = [(0, 0, 10, 10), (50, 50, 60, 60)]
    assert sorted(merge_boxes(boxes)) == [(0, 0, 10, 10), (50, 50, 60, 60)]

## 한 박스가 다른 박스 안에 완전히 들어 있으면 큰 박스만 남김
def test_merge_boxes_containment_keeps_outer():
    boxes = [(10, 10, 20, 20), (0, 0, 100, 100)]
    assert merge_boxes(boxes) == [(0, 0, 100, 100)]

## 일부만 겹치면 둘을 감싸는 사각형 하나가 됨
def test_merge_boxes_partail_overlap_becomes_bounding_box():
    boxes = [(0, 0, 10, 10), (5, 5, 20, 30)]
    assert merge_boxes(boxes) == [(0, 0, 20, 30)]

## A, B가 겹치고 B, C가 겹치면 A와 C가 직접 안 겹쳐도 셋이 하나가 됨
def test_merge_boxes_chain_overlap_becomes_one():
    boxes = [(0, 0, 10, 10), (8, 0, 20, 10), (18, 0, 30, 10)]
    assert merge_boxes(boxes) == [(0, 0, 30, 10)]

## 변만 맟닿고 넓이가 겹치지 않는다면 합치지 않음
def test_merge_boxes_touching_edges_are_not_merged():
    boxes = [(0, 0, 10, 10), (10, 0, 20, 10)]
    assert sorted(merge_boxes(boxes)) == [(0, 0, 10, 10), (10, 0, 20, 10)]

## 입력이 비어 있으면 결과도 빈 목록
def test_merge_boxes_empty():
    assert merge_boxes([]) == []

## 입력 순서가 달라도 결과가 같아야 함
def test_merge_boxes_order_independent():
    a = [(0, 0, 10, 10), (5, 5, 20, 20), (100, 100, 110, 110)]
    assert sorted(merge_boxes(a)) == sorted(merge_boxes(list(reversed(a))))

# 좌표 보정
## 이미지 안에 있으면 그대로
def test_clip_box_inside_is_unchanged():
    assert clip_box((10, 20, 30, 40), 100, 100) == (10, 20, 30, 40)

## 이미지 밖으로 빠져나간 부분은 잘라냄
def test_clip_box_cuts_outside_part():
    assert clip_box((-5, 10, 120, 150), 100, 100) == (0, 10, 100, 100)

## 완전히 밖이거나 넓이가 0이 되면 None
def test_clip_box_returns_none_when_no_area_left():
    assert clip_box((200, 200, 300, 300), 100, 100) is None
    assert clip_box((10, 10, 10, 50), 100, 100) is None

# YOLO 라벨 형식
## 픽셀 좌표를 (중심x, 중심y, 폭, 높이)로 바꾸고 이미지 크기로 나눔
def test_to_yolo_known_values():
    cx, cy, bw, bh = to_yolo((100, 200, 300, 400), 1000, 2000)
    assert cx == pytest.approx(0.2)
    assert cy == pytest.approx(0.15)
    assert bw == pytest.approx(0.2)
    assert bh == pytest.approx(0.1)

## 이미지 전체를 덮는 박스는 중심 0,5, 크기 1.0
def test_yolo_full_image_box():
    assert to_yolo((0, 0, 1920, 1000), 1920, 1000) == pytest.approx((0.5, 0.5, 1.0, 1.0))

# COCO 라벨 읽기
## COCO의 bbox는 [x, y, 폭, 높이]인데 여기서는 (x1, y1, x2, y2)로 바꿔 이미지를 읽음
def make_coco():
    return {
        "images": [
            {"id": 0, "file_name": "a.jpg"},
            {"id": 1, "file_name": "b.jpg"},
            {"id": 2, "file_name": "empty.jpg"}
        ],
        "annotations": [
            {"id": 0, "image_id": 0, "category_id": 2, "bbox": [10, 20, 30, 40]},
            {"id": 1, "image_id": 0, "category_id": 1, "bbox": [100, 100, 5, 5]},
            {"id": 2, "image_id": 1, "category_id": 2, "bbox": [0, 0, 50, 50]}
        ]
    }

def test_boxes_by_image_converts_xywh_to_corners():
    got = boxes_by_image(make_coco())
    assert sorted(got["a.jpg"]) == [(10, 20, 40, 60), (100, 100, 105, 105)]
    assert got["b.jpg"] == [(0, 0, 50, 50)]

## 연기 없는 이미지도 빈 목록으로 들어 있어야 함
def test_boxes_by_image_keeps_images_without_annotations():
    assert boxes_by_image(make_coco())["empty.jpg"] == []

## 고불투명(1)과 저불투명(2)을 구분하지 않고 모두 같은 연기 박스로 취급
def test_boxes_by_image_ignores_category():
    got = boxes_by_image(make_coco())
    assert len(got["a.jpg"]) == 2