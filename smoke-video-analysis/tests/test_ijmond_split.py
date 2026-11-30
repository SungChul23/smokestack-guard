import pytest
from src.ijmond_split import day_of, split_by_day

def make(days, per_day):
    return [f"kooks_2__2024-08-{d:02d}T10-00-{i:02d}Z_frame_{i}_.jpg.rf.x.jpg" for d in days for i in range(per_day)]

# 날짜 뽑기
## 파일명에서 촬영 날짜만 뽑음
def test_day_of():
    assert day_of("kooks_2__2024-08-28T10-06-56Z_frame_1743_jpg.rf.abc.jpg") == "2024-08-28"

## 날짜가 없는 파일명은 오류
def test_day_of_bad_name_raises():
    with pytest.raises(ValueError):
        day_of("something_else.jpg")

# 날짜 단위 분할
## 같은 날의 이미지는 학습과 검증에 나뉘어 들어가지 않음
def test_split_never_shares_a_day():
    names = make(range(1, 21), 5)
    tr, va = split_by_day(names, 0.2, seed = 0)
    assert {day_of(n) for n in tr}.isdisjoint({day_of(n) for n in va})

## 모든 이미지가 정확히 한쪽에만 들어감
def test_split_is_a_partition():
    names = make(range(1, 21), 5)
    tr, va = split_by_day(names, 0.2, seed = 0)
    assert sorted(tr + va) == sorted(names)
    assert set(tr).isdisjoint(va)

## 비율: 날짜 10개 x 10장, 20%면 검증은 정확히 20장
def test_split_ratio():
    names = make(range(1, 11), 10)
    tr, va = split_by_day(names, 0.2, seed = 0)
    assert len(va) == 20 and len(tr) == 80

## 같은 시드면 같은 결과, 다른 시드면 달라짐
def test_split_reproducible():
    names = make(range(1, 31), 3)
    assert split_by_day(names, 0.2, seed = 1) == split_by_day(names, 0.2, seed = 1)
    assert split_by_day(names, 0.2, seed = 1)[1] != split_by_day(names, 0.2, seed = 2)[1]

## 날짜가 2개뿐이여도 양쪽 다 비지 않음
def test_split_both_nonempty_with_two_days():
    tr, va = split_by_day(make([1, 2], 3), 0.2, seed = 0)
    assert tr and va

## 날짜가 1개뿐이면 나눌 수 없으므로 오류
def test_split_sigle_day_raises():
    with pytest.raises(ValueError):
        split_by_day(make([1], 5), 0.2, seed = 0)
