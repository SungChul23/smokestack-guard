"""리포트 요약의 '이름 … 외 N곳': N은 실려 온 목록 길이가 아니라 전체 수 기준이다(목록은 상위 몇 곳만 온다)."""

from app.tools.render import _names


def test_rest_counts_from_total_not_list_length():
    top10 = [f"굴뚝 {i}" for i in range(1, 11)]
    assert _names(top10, 1188) == "굴뚝 1, 굴뚝 2, 굴뚝 3 외 1185곳"


def test_no_rest_when_all_shown():
    assert _names(["가", "나"], 2) == "가, 나"
    assert _names(["가", "나", "다"], 3) == "가, 나, 다"


def test_short_list_with_bigger_total():
    assert _names(["가", "나", "다"], 139) == "가, 나, 다 외 136곳"
