from src.detect_dataset import classify_image, exclude_fire_only, filter_smoke_labels, parse_name, smoke_ratio, split_items

# 테스트용 가짜 이미지 정보를 만드는 도우미
def item(prefix, num, kind):
    return {"prefix": prefix, "num": num, "kind": kind}

# 라벨과 이미지 종류
## 불꽃(1) 라벨은 지우고 연기(0)만 남김
def test_filter_smoke_labels_keeps_only_class0():
    boxes = [(0, 0.5, 0.4, 0.2, 0.3), (1, 0.1, 0.2, 0.05, 0.06), (0, 0.7, 0.7, 0.1, 0.1)]
    assert filter_smoke_labels(boxes) == [(0, 0.5, 0.4, 0.2, 0.3), (0, 0.7, 0.7, 0.1, 0.1)]

## 이미지 종류 분류
def test_classify_image_four_cases():
    assert classify_image([(0, 0.5, 0.5, 0.2, 0.2)]) == "smoke"                             # 연기만                 
    assert classify_image([(0, 0.5, 0.5, 0.2, 0.2), (1, 0.1, 0.1, 0.1, 0.1)]) == "smoke"    # 연기 + 불꽃은 smoke (포함)
    assert classify_image([(1, 0.1, 0.1, 0.1, 0.1)]) == "fire_only"                           # 불꽃만 (제외 대상)
    assert classify_image([]) == "empty"                                                    # 아무것도 없음 

## 제외 결정의 핵심 (불꽃만은 제외, 빈 이미지는 유지 를 한 번에 검증)
def test_exclude_fire_only_keeps_empty_and_smoke():
    items = [item("A", 0, "smoke"), item("A", 1, "fire_only"), item("A", 2, "empty")]
    assert [i["kind"] for i in exclude_fire_only(items)] == ["smoke", "empty"]

## 파일명에서 접두어와 번호 분리 
def test_parse_name():
    assert parse_name("AoF00012") == ("AoF", 12)
    assert parse_name("PublicDataset01054") == ("PublicDataset", 1054)
    assert parse_name("WEB00000") == ("WEB", 0)

# 분할
## 번호 순으로 앞쪽은 연기 없음, 뒤쪽은 연기인 가짜 데이터
def make_prefix(prefix, n, empty_first = 0):
    return [item(prefix, i, "empty" if i < empty_first else "smoke") for i in range(n)]

## 이미지를 구분하는 키
def key(i):
    return (i["prefix"], i["num"])

## 모든 이미지가 train/val/dropped 중 정확히 한 곳에 있는지
def test_split_covers_everything_without_overlap():
    items = make_prefix("AoF", 1000, 500) + make_prefix("WEB", 600, 200)
    train, val, dropped = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5)
    t, v, d = {key(i) for i in train}, {key(i) for i in val}, {key(i) for i in dropped}
    assert t.isdisjoint(v) and t.isdisjoint(d) and v.isdisjoint(d)                           # 서로 겹치지 않음
    assert t | v | d == {key(i) for i in items}                                              # 합치면 전체

## 접두어마다 검증이 약 10%인지
def test_val_size_is_about_ten_percent_per_prefix():
    items = make_prefix("AoF", 1000, 500) + make_prefix("WEB", 600, 200)
    _, val, _ = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5)
    for prefix, n in (("AoF", 1000), ("WEB", 600)):
        got = sum(1 for i in val if i["prefix"] == prefix)
        assert abs(got - n * 0.10) <= n * 0.02                                               # +- 2% 허용

## 검증이 "연속 블록 10개 + 번호 범위 전체에 퍼짐"인지 
def test_val_blocks_are_contiguous_and_spread_across_range():
    items = make_prefix("AoF", 1000, 500)
    _, val, _ = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5)
    nums = sorted(i["num"] for i in val)
    blocks, cur = [], [nums[0]]
    for a, b in zip(nums, nums[1:]):                                                            # 연속된 번호끼리 묶어 블록으로 세기
        if b == a + 1: 
            cur.append(b)
        else:
            blocks.append(cur); cur = [b]
    blocks.append(cur)
    assert len(blocks) == 10                                                                    # 블록 10개
    assert {b[0] * 10 // 1000 for b in blocks} == set(range(10))                                # 번호 범위 10분위에 하나씩

## 검증 블록 양옆 프레임이 학습에서 빠졌는지
def test_gap_frames_around_val_blocks_are_removed_from_train():
    items = make_prefix("AoF", 1000, 500)
    train, val, dropped = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5)
    val_nums = {i["num"] for i in val}
    for i in train:
        assert all(abs(i["num"] - v) > 5 for v in val_nums)                                             # 학습 이미지는 검증과 5번호 넘게 떨어짐
    assert len(dropped) > 0                                                                             # 실제로 뺀 것이 있어야 함

## 문제를 막는 핵심 테스트 (번호가 종류순 정렬이어도 분포가 맞는지)
def test_distribution_matches_even_when_numbers_are_sorted_by_kind():
    items = make_prefix("AoF", 2000, 1000)                                        # 앞 절반이 연기 없음, 뒤 절반이 연기
    train, val, _ = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5)         
    assert abs(smoke_ratio(val) - smoke_ratio(train)) * 100 <= 5                                        # 연기 이미지 비율 차이가 5% 이내

## 같은 입력이면 같은 겨로가, 입력 순서가 달라도 같은 결과 
def test_split_is_deterministic():
    items = make_prefix("AoF", 1000, 500) + make_prefix("WEB", 600, 200)
    a = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5)
    b = split_items(list(reversed(items)), val_ratio = 0.10, n_blocks = 10, gap = 5)
    assert [key(i) for i in a[1]] == [key(i) for i in b[1]]

## 이미지가 8장뿐인 접두어도 오류
def test_tiny_prefix_does_not_crash():
    items = make_prefix("PublicDataset", 8, 0)
    train, val, dropped = split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 1)
    assert len(train) + len(val) + len(dropped) == 8