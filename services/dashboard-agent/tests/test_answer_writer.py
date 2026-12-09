"""답 쓰기(app/answer_writer.py, 12-08 B-2): 켜져 있을 때만, 요약판으로 쓰고, 검사에 걸리면 코드 문장으로."""

from __future__ import annotations

import pytest

from app.answer_writer import check, facts_block
from app.facts import brief
from tests.test_chat import FakeBedrock, run, say, use

VALUE = ("value", {"scope": "stack_named", "name": "가나에너지(주) 1번", "period": "latest"})
RANK = ("rank", {"period": "yesterday", "top_n": 5})


@pytest.fixture
def writer_on(monkeypatch):
    monkeypatch.setenv("AGENT_ANSWER_WRITE", "1")


def test_off_by_default_keeps_the_code_sentence(pgdb):
    bd = FakeBedrock(use(VALUE), say("모델 글"))
    out = run(pgdb, bd, "가나에너지 1번 지금 NOx")
    assert "모델 글" not in out["text"] and len(bd.calls) == 1


def test_written_answer_replaces_the_sentence_and_code_adds_notices_and_footer(pgdb, writer_on):
    bd = FakeBedrock(use(VALUE), say("가나에너지(주) 굴뚝 1의 NOx는 **20.0 ppm**으로 기준의 40.0%이며 정상입니다."))
    out = run(pgdb, bd, "가나에너지 1번 지금 NOx")
    assert out["text"].startswith("가나에너지(주) 굴뚝 1의 NOx는 **20.0 ppm**")
    assert out["text"].endswith("2026-11-12 11:30 측정분 기준")  # 기준 시각 줄은 코드가 붙인다
    assert out["answer_by"] == "model" and any(s["stage"] == "답 쓰기" and "검사 통과" in s["detail"] for s in out["trace"]["steps"])
    sent = bd.calls[1]["messages"][0]["content"][0]["text"]
    assert sent.startswith("[질문]\n가나에너지 1번 지금 NOx") and "측정값(ppm)=20.0" in sent and "이 굴뚝" not in sent


def test_a_number_not_in_the_facts_falls_back_to_the_code_sentence(pgdb, writer_on):
    bd = FakeBedrock(use(VALUE), say("NOx는 25.5 ppm입니다."))
    out = run(pgdb, bd, "가나에너지 1번 지금 NOx")
    assert "25.5" not in out["text"] and "20.00 ppm" in out["text"] and out.get("answer_by") != "model"
    assert any(s["stage"] == "답 쓰기" and "사실에 없는 숫자 25.5" in s["detail"] for s in out["trace"]["steps"])


def test_a_markdown_table_in_the_answer_falls_back(pgdb, writer_on):
    bd = FakeBedrock(use(RANK), say("어제 순위입니다.\n| 굴뚝 | % |\n|---|---|\n| 가나에너지(주) 굴뚝 1 | 120.0 |"))
    out = run(pgdb, bd, "어제 순위")
    assert "|---|" not in out["text"] and any("마크다운 표" in s["detail"] for s in out["trace"]["steps"] if s["stage"] == "답 쓰기")


def test_model_failure_keeps_the_code_sentence(pgdb, writer_on):
    class Boom(FakeBedrock):
        def converse(self, **kw):
            if "toolConfig" not in kw:
                raise TimeoutError("read timeout")
            return super().converse(**kw)

    out = run(pgdb, Boom(use(VALUE)), "가나에너지 1번 지금 NOx")
    assert "20.00 ppm" in out["text"] and out["status"] == "ok"


def test_brief_gives_three_rows_and_a_table_note_not_the_whole_table(pgdb):
    out = run(pgdb, FakeBedrock(use(RANK)), "어제 순위")
    b = facts_block(out["results"])
    assert "위 3행:" in b and "표 1: 화면에 전체 3행이 표로 나간다" in b and "반드시 전할 것" not in b
    assert brief(out["results"][0], None).count("\n| ") == 4  # 머리줄 1 + 행 3


def test_check_rules():
    ctx = "측정값(ppm)=20.0, 기준 대비(%)=40.0"
    assert check("20.0 ppm, 40.0%입니다.", ctx) is None
    assert check("", ctx) == "빈 글" and check("# 제목\n20.0", ctx) == "마크다운 표·제목을 씀"
