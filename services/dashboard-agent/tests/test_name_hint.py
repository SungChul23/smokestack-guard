"""이름 사실 한 줄(12-06): 사업장 목록에 있는 이름만, 쓴 그대로 + 목록 후보. 회화 말은 이름이 아니다."""

import pytest

from app.tools.core import PsycopgDb


def test_a_name_in_the_question_gives_the_written_form_and_candidates(pgdb):
    from app.name_hint import name_hint

    line = name_hint(PsycopgDb(pgdb.conn), "가나에너지 1번 굴뚝 지금 값")
    assert line.startswith("[이름] '가나에너지'(쓴 그대로 name에) → 목록 후보: 가나에너지(주)")
    assert name_hint(PsycopgDb(pgdb.conn), "가나 굴뚝들 보여줘") == ""  # 두 글자 일부('가나')는 회사 이름과 같을 때만 이름(설계)


@pytest.mark.parametrize("q", ["아니 그거 말고", "값이 왜 비어 있어?", "지금 상태 어때?", "자주 끊긴 굴뚝 알려줘", "처벌 받으면 어떻게 돼", "경기도 사업장별로"])
def test_everyday_words_are_not_names(pgdb, q):
    from app.name_hint import name_hint

    assert name_hint(PsycopgDb(pgdb.conn), q) == ""


def test_the_line_goes_into_the_model_context(pgdb):
    from datetime import datetime

    from app.chat import AskInput, _context_block

    text = _context_block(AskInput(message="다라화학 1번 굴뚝 어제 평균"), PsycopgDb(pgdb.conn), [], datetime(2026, 11, 12, 11, 40))
    assert "[이름] '다라화학'(쓴 그대로 name에) → 목록 후보: 다라화학㈜" in text
