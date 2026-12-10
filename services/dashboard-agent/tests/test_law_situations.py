"""상황 지도·조문 트리(app/law_situations.py, 12-08): 원문을 조/항/호/목으로 자르고(요약 없음) 상황마다 정해 둔 마디가 실제로 있는지 본다."""

from __future__ import annotations

from app import law_situations as ls


def test_article_tree_cuts_paragraphs_and_items_without_changing_the_text():
    a = ls.tree()["act"]["제32조"]
    assert a["label"] == "제32조(측정기기의 부착 등)" and [k["label"] for k in a["kids"]][:3] == ["1항", "2항", "3항"]
    third = a["kids"][2]
    assert "다음 각 호의 행위를 하여서는 아니 된다" in third["lead"] and [h["label"] for h in third["kids"]] == ["1호", "2호", "3호", "4호"]
    assert third["kids"][3]["text"].startswith("4. 측정기기를 조작하여")


def test_every_situation_node_points_at_existing_text():
    """원문이 바뀌어 마디가 사라지면 여기서 걸린다(조 전체로 물러나는 것도 실패로 본다)."""
    for name, (meaning, nodes, _docs) in ls.SITUATIONS.items():
        assert meaning, name
        for law, jo, sel in nodes:
            got = ls.pick(law, jo, sel)
            assert got and all(t for _w, t in got), (name, law, jo, sel)
            if sel and not sel.startswith(("kw:", "span:")):
                assert got[0][0] != ls.tree()[law][jo]["label"], (name, law, jo, sel)  # 조 전체로 물러나지 않았다


def test_local_hits_cite_the_clause_and_skip_unknown_situations():
    hits, docs = ls.local_hits(["device_fault", "no_such"])
    assert [h.meta["title_ko"] for h in hits] == ["대기환경보전법 제32조(측정기기의 부착 등) 3항 2호", "대기환경보전법 제32조(측정기기의 부착 등) 4항", "대기환경보전법 제32조(측정기기의 부착 등) 5항"]
    assert all(h.doc_id == "air-act" and h.meta["effective_status"] == "현행" for h in hits) and docs == ["air-rule_appx-09", "air-rule_appx-36"]


def test_search_law_tool_offers_situations_by_meaning():
    from app.orch.prompts import LAW

    prop = LAW["toolSpec"]["inputSchema"]["json"]["properties"]["situation"]
    assert prop["items"]["enum"] == list(ls.SITUATIONS)  # 12-09: 칸 설명은 빼고 허용 값만(설명이 길어 모델이 헷갈림)


def test_law_agent_sees_only_the_law_bordering_service_terms():
    """12-08 측정: 법령 Agent가 '정도검사 주기'·'무효자료 기준'에 서비스 용어 explain을 골랐다. 법령 Agent에는 두 말만 보인다."""
    from app.orch.prompts import AGENTS

    _rules, tools = AGENTS["law"]
    ex = next(t for t in tools if t.get("toolSpec", {}).get("name") == "explain")
    assert ex["toolSpec"]["inputSchema"]["json"]["properties"]["term"]["enum"] == ["exceed_vs_violation", "tms"]


def test_situation_chunks_are_kept_even_past_the_cap():
    """12-08 측정: 8.5천 자짜리 별표 3(부착 대상)이 상한에 걸려 빠졌다. 상황이 넣은 조각은 상한과 상관없이 넣는다."""
    from app.docs_search import CAP_CHARS, DocSearch
    from tests.test_docs_search import FakeBr, FakeRt, hit

    big = hit("시행령 별표 3 부착대상 " + "다" * (CAP_CHARS + 500), doc_id="air-decree_appx-03")
    br = FakeBr("부착 대상입니다 [1].")
    DocSearch(FakeRt([big]), br, "KB1").search("측정기기 부착대상", question="굴뚝 자동측정 대상 사업장은?", situations=["no_device"])
    assert "시행령 별표 3 부착대상" in br.calls[0]["messages"][0]["content"][0]["text"]
