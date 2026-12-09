import pytest
from src.negatives import sample_negatives, all_negatives

def make():
    rows = [{"stem": f"E{i:03d}", "kind": "empty", "assigned": "train"} for i in range(50)]
    rows += [{"stem": f"S{i:03d}", "kind": "smoke", "assigned": "train"} for i in range(20)]
    rows += [{"stem": f"V{i:03d}", "kind": "empty", "assigned": "val"} for i in range(10)]
    rows += [{"stem": f"T{i:03d}", "kind": "empty", "assigned": "test"} for i in range(10)]
    return rows

# 연기 없는 이미지 뽑기
## 지정한 분할의 empty만 뽑음 (연기 이미지, 다른 분할은 섞이지 않음)
def test_only_empty_from_split():
    got = sample_negatives(make(), "train", 30, seed = 0)
    assert len(got) == 30
    assert all(s.startswith("E") for s in got)

## test분할은 오경보 측정용이라 뽑을 수 없음
def test_test_split_is_forbidden():
    with pytest.raises(ValueError):
        sample_negatives(make(), "test", 5, seed = 0)

## 같은 시드면 같은 결과
def test_reproducible():
    assert sample_negatives(make(), "train", 10, seed = 1) == sample_negatives(make(), "train", 10, seed = 1)

## 있는 것 보다 많이 달라고 하면 조용히 줄이지 않고 오류
def test_too_many_raises():
    with pytest.raises(ValueError):
        sample_negatives(make(), "val", 11, seed = 0)

## 중복 없이 정렬된 목록
def test_unique_sorted():
    got = sample_negatives(make(), "train", 50, seed = 0)
    assert got == sorted(set(got))

# 평가용 전체 목록
## test의 empty를 빠짐없이 모두 (불꽃만 있는 이미지나 다른 분할은 넣지 않음)
def test_all_negatives_takes_every_empty_of_split():
    rows = make() + [{"stem": "F000", "kind": "fire_only", "assigned" : "test"}]
    got = all_negatives(rows, "test")
    assert got == [f"T{i:03d}" for i in range(10)]