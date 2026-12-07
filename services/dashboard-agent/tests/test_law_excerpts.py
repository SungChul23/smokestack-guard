"""조건형 법령 카드 4개를 '원문을 미리 찾아 두고' 답한다(2026-12-03). 원문은 app/law_data/law_excerpts.json(scripts/build_law_excerpts.py)."""

from __future__ import annotations

import pytest

from app.chat import bedrock_usage, run_law_card
from app.docs_search import DocSearch
from app.tools import law_excerpts as lx
from tests.test_chat import FakeBedrock, say


@pytest.mark.parametrize(("ref", "key"), [("제16조", "제16조"), ("16조", "제16조"), ("제 23 조의2", "제23조의2"), ("별표 8", "별표8"), ("별표1의3", "별표1의3"), ("아무거나", None)])
def test_parse_ref(ref, key):
    assert lx.parse_ref(ref) == key


def test_law_text_returns_the_article_verbatim_without_a_model():
    r = run_law_card("law_text", {"law": "act", "ref": "16조", "view": "text"}, None, None)
    assert r.status == "ok" and r.summary["model"] is None and r.summary["fixed"]
    assert r.title == "대기환경보전법 제16조(배출허용기준)" and r.summary["text"].startswith("제16조(배출허용기준)")


def test_law_text_effective_view_and_pdf_annex_note():
    r = run_law_card("law_text", {"law": "rule", "ref": "별표 36", "view": "effective"}, None, None)
    assert r.status == "ok" and "시행일은 2026-07-15" in r.summary["text"] and r.notices == [lx.PDF_NOTE]


def test_law_text_unknown_article_is_a_clear_error():
    r = run_law_card("law_text", {"law": "act", "ref": "999조", "view": "text"}, None, None)
    assert r.status == "error" and "제999조를 찾지 못했습니다" in r.notices[0]


def test_term_from_the_definition_clause_and_fallback_when_unknown():
    r = run_law_card("term", {"query": "유효자료가 뭐야"}, None, None)
    assert r.status == "ok" and r.summary["model"] is None and "\"유효자료\"란 법 제16조에 따른 배출허용기준 초과여부를 판단할 수 있는 30분 평균치를 말한다" in r.summary["text"]
    assert "관제센터의 기능 및 운영 등에 관한 규정 제2조 정의" in r.summary["text"]
    # 정의 조항에 없는 말은 지금처럼 문서 검색으로(로컬은 지식 기반이 없어 '연결 전')
    assert run_law_card("term", {"query": "표준산소농도"}, None, None).status == "unsupported"


def test_limits_excerpts_use_only_the_current_section_and_the_named_facility():
    ex = lx.excerpts_for("limits", {"pollutant": "nox", "topic": "발전시설"})
    assert ex[0]["text"].startswith("질소산화물\n(NO2로서)\n2) 발전시설") and "2020년 1월 1일부터 적용" in ex[0]["source"]
    assert ex[-1]["source"].endswith("비고 1") and "표준산소농도" in ex[-1]["text"]
    assert all("2019년 12월 31일까지 적용" not in e["text"] for e in ex)  # 옛 기준(1.)은 쓰지 않는다


def test_limits_without_topic_lists_facility_kinds():
    ex = lx.excerpts_for("limits", {"pollutant": "sox"})
    assert ex[0]["text"].startswith("황산화물 배출허용기준의 시설 종류:") and "2) 발전시설" in ex[0]["text"]


def test_penalty_excerpts_find_the_matching_items():
    ex = lx.excerpts_for("penalty", {"query": "측정기기 미부착", "times": "1"})
    assert ex and "측정기기의 부착" in ex[0]["text"] and "별표 36" in ex[0]["source"]


def test_limits_and_penalty_show_verbatim_excerpts_without_a_model():
    r = run_law_card("penalty", {"query": "측정기기 미부착", "times": "1"}, None, None)
    assert r.status == "ok" and r.summary["model"] is None and "원문만 보여 드립니다" in r.summary["text"] and r.notices == [lx.PDF_NOTE]


def test_limits_with_a_model_summarizes_only_the_excerpts_and_is_logged_without_retrieve():
    bd = FakeBedrock(say("질소산화물 발전시설의 배출허용기준은 설치 시기와 연료에 따라 다르며, 원문 [1]의 표준산소농도 괄호 값을 함께 봅니다."))
    docs = DocSearch(rt=None, br=bd, kb_id="kb")  # rt(검색)는 쓰지 않는다
    r = run_law_card("limits", {"pollutant": "nox", "topic": "발전시설"}, docs, None)
    assert r.status == "ok" and r.summary["model"] and r.summary["retrieved"] is False and "[1]" in r.summary["text"]
    assert "검색" not in str(bd.calls[0].get("toolConfig", ""))  # 요약 호출 한 번(도구 없음)
    calls, tin, tout = bedrock_usage([r.to_dict()])
    assert [c["purpose"] for c in calls] == ["law_summary"] and tin > 0  # 검색(kb_retrieve) 없이 요약만


def test_summary_with_a_number_not_in_the_excerpts_is_dropped():
    bd = FakeBedrock(say("질소산화물 발전시설 기준은 999 ppm 이하입니다 [1]."))
    r = run_law_card("limits", {"pollutant": "nox", "topic": "발전시설"}, DocSearch(rt=None, br=bd, kb_id="kb"), None)
    assert r.summary["status"] == "unverified" and "999 ppm 이하입니다" not in r.summary["text"] and "확인하지 못해" in r.summary["text"]


def test_annex36_item7_outside_special_area_keeps_its_own_steps():
    """12-07 검토: 7호 가)의 이름 뒷부분이 다음 쪽 머리로 넘어가 밖 사업장에 안 기준(4차 허가취소)을 답했다. 변환 때 이름을 잇는다."""
    import json
    from pathlib import Path

    d = json.loads((Path(lx.__file__).parents[1] / "law_data" / "law_excerpts.json").read_text(encoding="utf-8"))
    for text in (next(p["text"] for p in d["penalty"] if "운전미숙" in p["text"]), d["laws"]["rule"]["annexes"]["별표36"]["text"]):
        out = text.index("특별대책지역 외에 있는 사업장인 경우")
        inside = text.index("대책지역 안에 있는 사업장인 경우")
        assert out < text.index("개선명령 개선명령 개선명령 조업정지", out) < inside  # 밖: 3차까지 개선명령, 4차 조업정지
        assert text.index("개선명령 개선명령 조업정지 허가취소", inside) > inside  # 안: 3차 조업정지, 4차 허가취소


def test_page_join_leaves_other_page_breaks_alone():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("ble", Path(lx.__file__).parents[2] / "scripts" / "build_law_excerpts.py")
    ble = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ble)
    table = "\n  나) 2010년 1월 1일 이후 설치시설 20(12) 이하\n16) 그 밖의 배출시설 200 이하\n===== PAGE 3 =====\n질소산화물\n"  # 별표 8: 표 줄이 쪽을 넘음
    other = "\n   나) 관리기준을 위\n반한 경우\n영업정지\n14) 다음 항목 법 등록취소\n===== PAGE 2 =====\n행한 경우\n"  # 가운데 새 항목
    assert ble.join_page_split(table) == table and ble.join_page_split(other) == other
