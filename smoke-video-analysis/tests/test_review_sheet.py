import pytest
from src.review_sheet import camera_of, clip_of, frame_of, order, paginate, summarize

A = "kooks_1__2024-10-31T06-51-46Z_frame_2488_jpg.rf.aaa.jpg"
B = "kooks_1__2024-10-31T06-51-46Z_frame_396_jpg.rf.bbb.jpg"
C = "hoogovens_6_7__2024-11-03T07-38-21Z_frame_927_jpg.rf.ccc.jpg"

# 파일 이름에서 카메라, 클립, 프레임 번호 따내기
def test_parse_name():
    assert camera_of(A) == "kooks_1"
    assert camera_of(C) == "hoogovens_6_7"
    assert clip_of(A) == clip_of(B) == "kooks_1__2024-10-31T06-51-46Z"
    assert frame_of(A) == 2488

# 프레임 번호는 문자가 아니라 숫자로 정렬 (396이 2488보다 앞)
def test_order_numeric_frames():
    assert order([A, C, B]) == [C, B, A]

# 페이지 나누기: 마지막 페이지는 모자라도 됨
def test_paginate():
    assert paginate(list(range(5)), 2) == [[0, 1], [2, 3], [4]]
    assert paginate([], 3) == []
    with pytest.raises(ValueError):
        paginate([1], 0)

# 카메라별 집계: 소문자도 받고, 오타, 빈칸은 "" (아직 안봄)
def test_summarize():
    rows = [{"camera": "kooks_1", "steam": "Y"}, {"camera": "kooks_1", "steam": "y"},
            {"camera": "kooks_1", "steam": "?"}, {"camera": "kooks_2", "steam": ""},
            {"camera": "kooks_2", "steam": "x"}, {"camera": "kooks_2", "steam": "N"}]
    s = summarize(rows)
    assert s["kooks_1"] == {"Y": 2, "?": 1}
    assert s["kooks_2"] == {"": 2, "N": 1}