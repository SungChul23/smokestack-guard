'''
- 검수 결과(review.csv의 행들) -> 크기 구간별 ok/maybe/fail 개수와 ok 비율
- 판단 기준이 "전체 ok 70% 이상, 어느 구간도 50% 미만 아님"이라 구간별 숫자가 정확해야 함
'''
import pytest

from src.review_summary import summarize

def row(verdict, bin_name):
    return {"verdict": verdict, "bin": bin_name}

def test_counts_and_ratio_per_bin():
    rows = [row("ok", "small"), row("maybe", "small"), row("ok", "large"), row("fail", "large"), row("ok", "large")]
    s = summarize(rows)
    assert s["small"]["ok"] == 1 and s["small"]["maybe"] == 1 and s["small"]["n"] == 2
    assert s["small"]["ok_ratio"] == pytest.approx(0.5)
    assert s["large"]["fail"] == 1 and s["large"]["ok_ratio"] == pytest.approx(2 / 3)

def test_all_row_sums_every_bin():
    rows = [row("ok", "small"), row("fail", "medium"), row("ok", "large")]
    s = summarize(rows)
    assert s["all"]["n"] == 3 and s["all"]["ok"] == 2
    assert s["all"]["ok_ratio"] == pytest.approx(2 / 3)

def test_empty_bin_has_zero_counts_and_no_ratio():
    s = summarize([row("ok", "small")])
    assert s["medium"]["n"] == 0
    assert s["medium"]["ok_ratio"] is None      # 0으로 나누지 않고 "없음"으로 둠

def test_bins_always_in_fixed_order():
    s = summarize([row("ok", "large")])
    assert list(s) == ["small", "medium", "large", "all"]

def test_unknown_verdict_is_error():
    with pytest.raises(ValueError):
        summarize([row("good", "small")])        # 오타가 ok 비율을 몰래 바꾸지 않도록

def test_blank_verdict_is_error():
    with pytest.raises(ValueError):
        summarize([row("", "small")])            # 검수가 덜 끝난 상태에서 집계하지 않도록