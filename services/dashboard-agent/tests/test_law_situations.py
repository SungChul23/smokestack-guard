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
            if sel and not sel.startswith("kw:"):
                assert got[0][0] != ls.tree()[law][jo]["label"], (name, law, jo, sel)  # 조 전체로 물러나지 않았다


def test_local_hits_cite_the_clause_and_skip_unknown_situations():
    hits, docs = ls.local_hits(["device_fault", "no_such"])
    assert [h.meta["title_ko"] for h in hits] == ["대기환경보전법 제32조(측정기기의 부착 등) 3항 2호", "대기환경보전법 제32조(측정기기의 부착 등) 4항", "대기환경보전법 제32조(측정기기의 부착 등) 5항"]
    assert all(h.doc_id == "air-act" and h.meta["effective_status"] == "현행" for h in hits) and docs == ["air-rule_appx-09", "air-rule_appx-36"]


def test_search_law_tool_offers_situations_by_meaning():
    from app.orch.prompts import LAW

    prop = LAW["toolSpec"]["inputSchema"]["json"]["properties"]["situation"]
    assert prop["items"]["enum"] == list(ls.SITUATIONS) and "falsify=측정값 조작·거짓 기록" in prop["description"]
