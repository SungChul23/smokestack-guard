import pytest
from src.detect_eval import at_conf, f1, judge, iou, match, summarize

# F1
## 알려진 값
def test_f1_known_value():
    assert f1(0.8, 0.6) == pytest.approx(2 * 0.8 * 0.6 / 1.4)

## 둘 다 0이여도 0으로 나누지 않음
def test_f1_zero():
    assert f1(0.0, 0.0) == 0.0

## 판정 경계: 0.5 이상 통과, 0.2 미만 미달
def test_judge_boundaries():
    assert judge(0.5) == "통과"
    assert judge(0.499) == "중간"
    assert judge(0.2) == "중간"
    assert judge(0.199) == "미달"

# 곡선 읽기
## 칸 1000개 곡선에서 conf 0은 첫 칸, conf 1은 마지막 칸
def test_at_conf_end():
    curve = list(range(1000))
    assert at_conf(curve, 0.0) == 0
    assert at_conf(curve, 1.0) == 999

## 중간 값은 가장 가까운 칸
def test_at_conf_middle():
    curve = list(range(1000))
    assert at_conf(curve, 0.383) == round(0.383 * 999)

#IoU
## 같은 박스는 1, 안 겹치면 0
def test_iou_same_and_disjoint():
    assert iou((0.5, 0.5, 0.2, 0.2), (0.5, 0.5, 0.2, 0.2)) == pytest.approx(1.0)
    assert iou((0.1, 0.1, 0.1, 0.1), (0.9, 0.9, 0.1, 0.1)) == 0.0

## 절반만 겹치는 경우: 겹침 0.5 / 합침 1.5 = 1/3
def test_iou_half_overlap():
    assert iou((0.5, 0.5, 0.2, 0.2), (0.6, 0.5, 0.2, 0.2)) == pytest.approx(1 / 3)

# match
## 기준 IoU에 따라 맞은 것으로 볼지가 달라짐
def test_match_threshold():
    g, p = [(0.5, 0.5, 0.2, 0.2)], [(0.6, 0.5, 0.2, 0.2)]
    assert match(g, p, 0.3) == (1, 1)
    assert match(g, p, 0.5) == (0, 0)

## 예측이 없으면 맞은 정답도 0
def test_match_no_preds():
    assert match([(0.5, 0.5, 0.2, 0.2)], [], 0.5) == (0, 0)

# 요약
## 박스 단위와 이미지 단위를 함께 계산
def test_summarize():
    box = (0.5, 0.5, 0.2, 0.2)
    items = [
        ([box], [box]),
        ([box], []),
        ([], [box]),
        ([], [])
    ]
    s = summarize(items)
    assert s["recall_iou50"] == pytest.approx(0.5)       # 정답 2개 중 1개
    assert s["precision_iou50"] == pytest.approx(0.5)    # 예측 2개 중 1개
    assert s["img_recall"] == pytest.approx(0.5)         # 연기 이미지 2장 중 1장
    assert s["img_false_alarm"] == pytest.approx(0.5)    # 연기 없는 이미지 2장 중 1장
    assert (s["n_smoke_img"], s["n_bg_img"]) == (2, 2)

## 연기 없는 이미지가 없으면 오경보율은 계산하지 않음
def test_summarize_no_background():
    s = summarize([([(0.5, 0.5, 0.2, 0.2)], [])])
    assert s["img_false_alarm"] is None