"""기간 말 → 칸(12-06): 기간 표현만 읽어 사실 한 줄로. 숫자·단위가 분명한 말만, 모르면 줄을 내지 않는다."""

import pytest

from app.time_words import time_hint


@pytest.mark.parametrize(("q", "want"), [
    ("최근 5일동안 값이 들어오다 자주 끊긴 굴뚝 top 5", "→ days=5"),
    ("아니면 4일동안의 평균 ppm이 가장 높은 굴뚝 top5는?", "→ days=4"),
    ("일주일동안 값의 공백이 가장 많은 굴뚝", "→ period=week"),
    ("한 주 동안 가동중지", "→ period=week"),
    ("지난 7일 평균", "→ days=7 (period=week와 같다)"),
    ("어제 초과한 굴뚝", "→ period=yesterday"),
    ("이번 달 초과 몇 번", "→ period=month"),
    ("지난달 성적", "→ period=last_month"),
    ("지금 NOx 가장 높은 굴뚝", "→ period=latest"),
])
def test_reads_only_clear_time_words(q, want):
    assert time_hint(q).endswith(want)


@pytest.mark.parametrize("q", ["고려제지 굴뚝 4 값", "3일 전 값", "4일 굴뚝", "굴뚝 1번 상태", "40일동안"])
def test_says_nothing_when_unsure(q):
    assert time_hint(q) == ""


def test_the_line_goes_into_the_model_context(pgdb):
    from datetime import datetime

    from app.chat import AskInput, _context_block
    from app.tools.core import PsycopgDb

    text = _context_block(AskInput(message="최근 5일 끊긴 굴뚝"), PsycopgDb(pgdb.conn), [], datetime(2026, 11, 12, 11, 40))
    assert "[기간 말] '최근 5일' → days=5" in text
