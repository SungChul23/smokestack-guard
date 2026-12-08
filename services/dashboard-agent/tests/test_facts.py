"""사실 묶음(app/facts.py, 12-08): 도구 결과에서 문장을 빼고 값·시각·코드가 정한 표시만 남기는지."""

from __future__ import annotations

from datetime import datetime

from app.facts import facts, facts_text
from app.tools.core import Meta, ToolResult, col
from tests.test_chat import FakeBedrock, run, use


def _result():
    return ToolResult("limit_status", "ok", title="전국 NOx 허용기준 초과 굴뚝",
                      columns=[col("subject", "굴뚝"), col("max_ratio_pct", "기간 중 최고 비율", "%"), col("max_at", "최고 시각")],
                      rows=[{"subject": "가나에너지(주) 굴뚝 1", "max_ratio_pct": 120.04, "max_at": datetime(2026, 11, 11, 12, 30), "stack_key": "S1|1"},
                            {"subject": "다라화학 굴뚝 2", "max_ratio_pct": None, "max_at": None, "stack_key": "S2|2"}],
                      summary={"n_matched": 2, "n_sites": 2, "text": "문장은 넣지 않는다"},
                      meta=Meta(item="nox", period_label="2026-11-11(수) 하루", as_of=datetime(2026, 11, 12, 9, 0)),
                      notices=["판단 보류 1건(측정 상태 이상)은 예측하지 않았습니다."])


def test_facts_keep_values_times_and_code_notices_but_not_sentences_or_internal_keys():
    f = facts(_result())
    assert f["기준"] == {"물질": "nox", "기간": "2026-11-11(수) 하루", "자료 시각": "2026-11-12 09:00"}
    assert f["핵심 값"] == {"조건에 맞는 굴뚝 수": 2, "사업장 수": 2}  # summary의 글(text)은 넣지 않는다
    assert f["행"][0] == {"굴뚝": "가나에너지(주) 굴뚝 1", "기간 중 최고 비율(%)": 120.04, "최고 시각": "2026-11-11 12:30"}
    assert f["행"][1]["기간 중 최고 비율(%)"] == "값 없음"  # None은 0이 아니라 '값 없음'
    assert all("stack_key" not in row for row in f["행"])  # columns에 없는 내부 칸은 뺀다
    assert f["반드시 전할 것"] == ["판단 보류 1건(측정 상태 이상)은 예측하지 않았습니다."]


def test_facts_cut_long_tables_and_say_so():
    r = _result()
    r.rows = r.rows * 8
    f = facts(r, max_rows=10)
    assert len(f["행"]) == 10 and f["행 수"] == 16 and "전체 16행" in f["잘림"]
    assert "앞 10행만" in facts_text(r)


def test_law_and_term_results_pass_their_fixed_text_as_the_fact():
    law = ToolResult("search_law", "ok", title="법령 검색", summary={"text": "개선명령을 받습니다 [1].\n근거:\n[1] 대기환경보전법 제33조", "model": "haiku", "tokens_in": 9})
    f = facts(law)
    assert f["정해진 글"].startswith("개선명령을 받습니다") and "핵심 값" not in f  # 모델·토큰 같은 기록용 칸은 빼다


def test_real_tool_result_from_the_test_db_becomes_facts(pgdb):
    out = run(pgdb, FakeBedrock(use(("limit_status", {"condition": "exceed", "period": "yesterday"}))), "어제 NOx 초과한 곳")
    t = facts_text(out["results"][0])
    assert t.startswith("[limit_status]") and "자료 시각=" in t and "가나에너지(주) 굴뚝 1" in t
    assert out["text"].split("\n")[1] not in t  # 코드 문장(render)은 사실 묶음에 없다


def test_a_single_value_gets_its_stage_from_code():
    r = ToolResult("stack_value", "ok", title="가나에너지(주) 굴뚝 1", summary={"value": 42.5, "limit_value": 50.0, "ratio_pct": 85.0})
    assert facts(r)["핵심 값"] == {"측정값(ppm)": 42.5, "허용기준(ppm)": 50.0, "기준 대비(%)": 85.0, "단계": "경고"}



def test_rows_become_a_markdown_table_with_headers_once():
    t = facts_text(_result())
    assert "| 굴뚝 | 기간 중 최고 비율(%) | 최고 시각 |" in t and "|---|---|---|" in t
    assert "| 가나에너지(주) 굴뚝 1 | 120.04 | 2026-11-11 12:30 |" in t and "| 다라화학 굴뚝 2 | 값 없음 | 값 없음 |" in t
