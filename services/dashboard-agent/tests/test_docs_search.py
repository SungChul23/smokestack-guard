"""법령·문서 검색(app/docs_search.py): 가짜 지식 기반·가짜 모델로 규칙(현행만, 숫자·인용 확인, 출처 줄, 출력 근거 확인)을 확인한다."""

from __future__ import annotations

import pytest

from app import guard_result as gr
from app.chat import AskInput, ask
from app.docs_search import DocSearch, bad_citations, compose_text, unsupported_numbers
from app.tools.core import PsycopgDb
from tests.conftest import NOW
from tests.test_chat import FakeBedrock, FakeGuardrail, say, use


def hit(text, **meta):
    m = {"law_name": "대기환경보전법 시행규칙", "title_ko": "대기환경보전법 시행규칙 별표 7", "effective_date": "2025-01-01", "effective_status": "현행", **meta}
    return {"content": {"text": text}, "score": 0.8, "metadata": m, "location": {"s3Location": {"uri": "s3://b/docs/x.md"}}}


class FakeRt:
    def __init__(self, results):
        self.results, self.calls = results, []

    def retrieve(self, **kw):
        self.calls.append(kw)
        return {"retrievalResults": list(self.results)}


class FakeBr:
    def __init__(self, text):
        self.text, self.calls = text, []

    def converse(self, **kw):
        self.calls.append(kw)
        return {"output": {"message": {"content": [{"text": self.text}]}}, "usage": {"inputTokens": 900, "outputTokens": 80}}


BODY = "측정기기의 정도검사는 매 2년마다 받아야 한다. <!-- 쪽 3 -->"


def search(summary, results=None, **kw):
    rt = FakeRt([hit(BODY)] if results is None else results)
    d = DocSearch(rt, FakeBr(summary), "KB1")
    return d, rt, d.search("정도검사 주기", **kw)


def test_search_uses_current_documents_only():
    _d, rt, _ans = search("정도검사는 2년마다입니다 [1].", question="정도검사 주기가 어떻게 돼?")
    assert rt.calls  # 검색은 했다
    for c in rt.calls:  # 구판을 피한다: 모든 검색 줄에 효력 '현행' 필터가 있다(필터 없는 줄이 없다)
        vc = c["retrievalConfiguration"]["vectorSearchConfiguration"]
        assert "effective_status" in str(vc.get("filter")) and "현행" in str(vc.get("filter"))
        assert vc["overrideSearchType"] == "HYBRID"


def test_named_document_is_searched_inside_that_document_and_still_current_only():
    rt = FakeRt([hit(BODY)])
    DocSearch(rt, FakeBr("값은 2년입니다 [1]."), "KB1").search("정도검사 주기", question="시행규칙 별표 7 정도검사 주기")
    filters = [str(c["retrievalConfiguration"]["vectorSearchConfiguration"].get("filter")) for c in rt.calls]
    assert any("별표7" in f for f in filters) and all("현행" in f for f in filters)


def test_ok_answer_has_code_made_sources():
    _d, _rt, ans = search("정도검사는 매 2년마다 받습니다 [1].")
    assert ans.status == "ok" and ans.summary and ans.rows[0]["n"] == 1 and ans.rows[0]["pages"] == "3"
    text = compose_text(ans, "정도검사 주기")
    assert text.startswith("정도검사는 매 2년마다 받습니다 [1].") and "근거:" in text
    assert "[1] 대기환경보전법 시행규칙 별표 7 (2025-01-01 시행, 현행) · 쪽 3" in text


def test_a_number_not_in_the_sources_drops_the_summary_and_keeps_the_sources():
    _d, _rt, ans = search("정도검사는 매 5년마다 받습니다 [1].")  # 근거는 2년
    assert ans.status == "unverified" and ans.summary == "" and ans.rows
    assert "5" in ans.notes[0] and "근거만 보여" in ans.notes[0]
    text = compose_text(ans, "정도검사 주기")
    assert "5년마다" not in text and "[1] 대기환경보전법" in text


def test_citation_numbers_must_point_at_real_sources():
    assert bad_citations("가나 [1] 다라 [3]", 2) == ["3"]
    _d, _rt, ans = search("매 2년마다입니다 [2].")
    assert ans.status == "unverified"
    assert unsupported_numbers("2년마다 [1], 제2조", "[1] 2년 ... 제2조") == []
    assert unsupported_numbers("5년마다", "[1] 2025-01-01 시행 2년") == ["5"]  # '2025' 안의 5는 근거가 아니다
    assert unsupported_numbers("1월부터 1,500원", "2025-01-01 시행 1500원") == []  # 01=1, 쉼표는 무시


def test_no_current_source_is_an_honest_empty_answer():
    d = DocSearch(FakeRt([]), FakeBr("무엇이든"), "KB1")
    ans = d.search("없는 내용")
    assert ans.status == "empty" and "찾지 못했습니다" in compose_text(ans, "없는 내용") and d.br.calls == []  # 근거가 없으면 모델을 부르지 않는다


def _ask(pgdb, bedrock, docs, guardrail=None):
    return ask(AskInput(message="정도검사 주기가 어떻게 돼?", sub="t"), db=PsycopgDb(pgdb.conn), bedrock=bedrock, now=NOW, favorites=[], guardrail=guardrail, docs=docs)


def test_chat_flow_law_question_gets_a_sourced_summary(pgdb):
    d = DocSearch(FakeRt([hit(BODY)]), FakeBr("정도검사는 매 2년마다 받습니다 [1]."), "KB1")
    out = _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"}))), d)
    assert out["status"] == "ok" and out["text"].startswith("정도검사는 매 2년마다") and "[1] 대기환경보전법" in out["text"]
    assert out["result"]["rows"][0]["source"].startswith("대기환경보전법 시행규칙 별표 7")
    stages = [s["stage"] for s in out["trace"]["steps"]]
    assert {"법령 검색 요청", "문서 검색", "문서 요약", "숫자·인용 확인"} <= set(stages)
    assert any("현행만" in s["detail"] for s in out["trace"]["steps"] if s["stage"] == "문서 검색")


def test_chat_flow_output_guardrail_gets_the_sources_as_grounding_and_can_block(pgdb):
    d = DocSearch(FakeRt([hit(BODY)]), FakeBr("정도검사는 매 2년마다 받습니다 [1]."), "KB1")
    gd = FakeGuardrail()
    _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"}))), d, gd)
    src, text, grounding = gd.seen[-1]
    assert src == "OUTPUT" and text.startswith("정도검사는") and "2년마다" in grounding and "별표 7" in grounding

    class Blocking(FakeGuardrail):
        def check(self, source, text, grounding=None, query=None):
            if source == "OUTPUT":
                return gr.Result(True, [gr.Hit("grounding", "GROUNDING", "BLOCKED")], False, gr.BLOCKED_OUTPUT, True, 7.0)
            return super().check(source, text, grounding, query)

    out = _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"}))), d, Blocking())
    assert "매 2년마다 받습니다 [1]" not in out["text"] and "[1] 대기환경보전법" in out["text"] and gr.BLOCKED_OUTPUT in out["text"]


def test_chat_flow_search_failure_is_a_plain_message_not_a_crash(pgdb):
    class Boom:
        def search(self, *a, **k):
            raise TimeoutError("read timeout")

    out = _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"})), say("끝")), Boom())
    assert "법령 검색에 실패했습니다" in out["text"]
    assert any("실패(TimeoutError)" in s["detail"] for s in out["trace"]["steps"] if s["stage"] == "문서 검색")


def test_chat_flow_without_the_knowledge_base_only_records_the_request(pgdb):
    out = _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"})), say("끝")), None)
    assert "연결되지 않았습니다" in out["text"] and "정도검사 주기" in out["text"]


def test_docsearch_auto_mode_stays_off_when_retrieve_is_not_allowed(monkeypatch):
    import app.docs_search as ds

    monkeypatch.setattr(ds, "_state", {"d": None, "retry_at": 0.0})
    monkeypatch.delenv("DOCS_SEARCH_ENABLED", raising=False)
    calls = []

    def denied():
        calls.append(1)
        raise PermissionError("AccessDenied: bedrock:Retrieve")

    monkeypatch.setattr(ds, "_make", denied)
    assert ds.get_docsearch() is None and ds.get_docsearch() is None and len(calls) == 1
    monkeypatch.setenv("DOCS_SEARCH_ENABLED", "0")
    assert ds.get_docsearch() is None and len(calls) == 1
    ok = object()
    monkeypatch.setenv("DOCS_SEARCH_ENABLED", "1")
    monkeypatch.setattr(ds, "_make", lambda: ok)
    assert ds.get_docsearch() is ok


def test_unverified_answer_shows_sources_only(pgdb):
    d = DocSearch(FakeRt([hit(BODY)]), FakeBr("매 5년마다입니다 [1]."), "KB1")
    out = _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"}))), d)
    assert out["results"][0]["summary"]["status"] == "unverified" and "5년마다" not in out["text"]


@pytest.mark.parametrize("pollutant,expect", [("nox", "질소산화물"), ("dust", "먼지"), (None, "")])
def test_pollutant_is_added_to_the_search_text(pollutant, expect):
    rt = FakeRt([hit(BODY)])
    DocSearch(rt, FakeBr("매 2년마다 [1]."), "KB1").search("배출허용기준", pollutant)
    assert all(expect in c["retrievalQuery"]["text"] for c in rt.calls)


def test_grounded_checks_use_the_longer_timeout_client():
    from app.guardrail import Guardrail

    class Br:
        def __init__(self, name):
            self.name, self.calls = name, []

        def apply_guardrail(self, **kw):
            self.calls.append(kw)
            return {"action": "NONE", "assessments": []}

    class Ssm:
        def get_parameters(self, Names):  # noqa: N803
            return {"Parameters": [{"Name": n, "Value": v} for n, v in zip(Names, ["gid", "3", "none"], strict=True)]}

    fast, slow = Br("fast"), Br("slow")
    g = Guardrail(fast, Ssm(), slow)
    g.check("INPUT", "질문")
    g.check("OUTPUT", "요약", grounding="근거 조각", query="질문")
    assert len(fast.calls) == 1 and len(slow.calls) == 1  # 근거가 있는 검사만 느린 클라이언트로


def test_agent_ask_record_counts_the_law_summary_tokens_and_marks_the_answer_as_rag(pgdb, caplog):
    import json

    d = DocSearch(FakeRt([hit(BODY)]), FakeBr("정도검사는 매 2년마다 받습니다 [1]."), "KB1")
    with caplog.at_level("INFO", logger="agent"):
        _ask(pgdb, FakeBedrock(use(("search_law", {"query": "정도검사 주기"}))), d)
    rec = next(json.loads(r.message) for r in caplog.records if '"event": "agent_ask"' in r.message)
    assert rec["answer_by"] == "rag" and rec["bedrock"]["tokens_in"] == 100 + 900 and rec["bedrock"]["tokens_out"] == 10 + 80
    assert rec["bedrock"]["out"][0]["tools"][0] == {"tool": "search_law", "args": {"query": "정도검사 주기"}}


def _many(doc_counts):
    out = []
    for doc, n in doc_counts:
        out += [hit(f"{doc} 본문 {i} 정도검사", law_name=doc, title_ko=f"{doc} {i}") for i in range(n)]
    return out


def test_generic_questions_fetch_ten_and_spread_the_five_over_documents(monkeypatch):
    """(켰을 때) 시행규칙 조각이 상위를 채워도 다른 문서(시행령·고시)의 근거가 5개 안에 들어온다."""
    import app.docs_search as ds

    monkeypatch.setattr(ds, "DIVERSIFY", True)
    rt = FakeRt(_many([("대기환경보전법 시행규칙", 6), ("대기환경보전법 시행령", 2), ("형식승인 고시", 2)]))
    d = DocSearch(rt, FakeBr("요약 [1]"), "KB1", top=8)  # 가짜 자료가 10개뿐이라 남길 개수를 정해 둔다
    ans = d.search("정도검사 주기", question="정도검사 주기가 어떻게 돼?")
    assert all(c["retrievalConfiguration"]["vectorSearchConfiguration"]["numberOfResults"] == 10 for c in rt.calls)
    sources = [r["source"] for r in ans.rows]
    assert len(sources) == 8
    assert any("시행령" in s for s in sources) and any("형식승인" in s for s in sources)  # 밀려나지 않는다
    assert [r["n"] for r in ans.rows] == list(range(1, 9))  # 번호는 다시 매긴다(요약의 [n] 인용과 맞아야 한다)


def test_a_named_document_keeps_its_own_chunks_and_five_results(monkeypatch):
    """'시행령 별표 8'처럼 문서를 지목하면 그 문서 조각을 그대로 쓴다(켰을 때도 문서별로 흩지 않는다)."""
    import app.docs_search as ds

    monkeypatch.setattr(ds, "DIVERSIFY", True)
    rt = FakeRt(_many([("대기환경보전법 시행령", 6), ("대기환경보전법 시행규칙", 2)]))
    d = DocSearch(rt, FakeBr("요약 [1]"), "KB1")
    d.search("시행령 별표 8", question="시행령 별표 8에는 뭐가 있어?")
    assert all(c["retrievalConfiguration"]["vectorSearchConfiguration"]["numberOfResults"] == ds.TOP for c in rt.calls)


def test_spreading_is_off_by_default():
    import app.docs_search as ds

    assert ds.DIVERSIFY is False
    rt = FakeRt(_many([("대기환경보전법 시행규칙", 6), ("대기환경보전법 시행령", 2)]))
    d = DocSearch(rt, FakeBr("요약 [1]"), "KB1")
    d.search("정도검사 주기", question="정도검사 주기가 어떻게 돼?")
    assert all(c["retrievalConfiguration"]["vectorSearchConfiguration"]["numberOfResults"] == ds.TOP for c in rt.calls)


# ── 12-06: 법령 Agent가 고른 문서·검색어 넓히기·질문에 답하는 요약·원문 링크 ─────────
def test_law_docs_copy_matches_the_rag_docs_catalog():
    """app/law_docs.json은 services/rag-docs/docs_catalog.csv(A 담당)의 사본이다. 원본이 바뀌면 다시 만든다."""
    import csv
    from pathlib import Path

    from app import law_docs

    src = Path(__file__).resolve().parents[2] / "rag-docs" / "docs_catalog.csv"
    want = [{k: r[k] for k in ("doc_id", "law_name", "title_ko", "authority_class", "effective_status")} for r in csv.DictReader(src.open(encoding="utf-8"))]
    assert law_docs.docs() == want


def test_search_text_keeps_the_users_words_without_a_word_list():
    """12-08: 질문 낱말로 법령 용어를 덧붙이던 LAW_TERMS·ASK_TERMS를 지웠다(상황은 situation, 용어는 법령 Agent의 검색어)."""
    from app.docs_search import search_text

    assert search_text("영업정지 횟수", "몇 번 넘으면 영업정지야?") == "영업정지 횟수 몇 번 넘으면 영업정지야?"
    assert search_text("정도검사 주기", "정도검사 주기", "nox") == "정도검사 주기 질소산화물"  # 같은 말은 두 번 넣지 않는다


def test_situation_puts_the_original_clause_first_and_drops_long_search_chunks_of_the_same_document():
    """상황 지도(12-08): 상황의 원문 마디가 먼저, 상황이 넣은 문서의 일반 검색 조각은 빼고(규칙 ①), 글자 상한을 넘으면 뒤에서 뺀다(규칙 ③)."""
    from app import docs_search

    long_act = hit("대기환경보전법 본문 긴 조각 " + "가" * 3000, doc_id="air-act")
    annex = hit("별표 36 행정처분기준 측정기기 2차 위반 조업정지 <!-- 쪽 12 -->", doc_id="air-rule_appx-36")
    other = hit("다른 문서 " + "나" * 7000, doc_id="tms-center")
    rt = FakeRt([long_act, annex, other])
    br = FakeBr("측정기기를 조작하면 처벌받습니다 [1].")
    ans = DocSearch(rt, br, "KB1").search("측정기기 조작 벌칙", question="측정값 조작하면 처벌 받아?", situations=["falsify"])
    context = br.calls[0]["messages"][0]["content"][0]["text"]
    assert ans.rows[0]["source"].startswith("대기환경보전법 제32조(측정기기의 부착 등) 3항 4호")
    assert "거짓으로 측정결과를 작성하는 행위" in context and "하여서는 아니 된다" in context  # 호 + 그 항의 머리 문장
    assert "긴 조각" not in context  # 규칙 ①: 상황이 넣은 air-act의 검색 조각은 뺀다
    assert len(context) < docs_search.CAP_CHARS + 2000  # 규칙 ③: 7천 자짜리 다른 문서 조각은 상한에 걸려 빠진다
    for c in rt.calls:
        assert "현행" in str(c["retrievalConfiguration"]["vectorSearchConfiguration"].get("filter"))


def test_picked_documents_filter_by_doc_id_and_unknown_ids_are_ignored():
    rt = FakeRt([hit(BODY, doc_id="air-rule_appx-36")])
    DocSearch(rt, FakeBr("처분은 경고입니다 [1]."), "KB1").search("측정기기 고장 방치", question="측정기 고장 놔두면?", docs=["air-rule_appx-36", "no-such-doc"])
    import json

    flt = json.dumps([c["retrievalConfiguration"]["vectorSearchConfiguration"].get("filter") for c in rt.calls], ensure_ascii=False)
    assert '"doc_id", "value": "air-rule_appx-36"' in flt and "no-such-doc" not in flt


def test_the_summary_is_asked_to_answer_the_question_and_sources_carry_the_law_link():
    from app.docs_search import ANSWER_MAX_TOKENS, compose_text

    br = FakeBr("고장 난 채로 두면 1차 경고를 받습니다 [1].")
    ans = DocSearch(FakeRt([hit(BODY, doc_id="air-rule_appx-36")]), br, "KB1").search("측정기기 고장 방치", question="측정기 고장 놔두면?")
    system = br.calls[0]["system"][0]["text"]
    assert "첫 문장은 질문에 대한 직접 답" in system and "'없다'고 단정하지 않는다" in system
    assert br.calls[0]["inferenceConfig"]["maxTokens"] == ANSWER_MAX_TOKENS
    text = compose_text(ans, "측정기기 고장 방치")
    assert "원문 https://www.law.go.kr/법령/" in text


def test_over_rate_gives_the_coefficient_band_from_annex_4():
    """기준 대비 %를 초과율과 별표 4 계수 구간으로(넓은 표에서 열을 밀려 읽었다, 12-11 실측 #18). 계수는 원문 사본에 있다."""
    import re

    from app import law_situations
    from app.docs_search import OVER_RATE_BANDS, over_rate

    assert over_rate(268) == "[기준 대비 268%는 배출허용기준 초과율 168%이고, 시행령 별표 4의 초과율별 부과계수 구간 '100% 이상 200% 미만'(계수 3.0)에 든다]"
    assert "'20% 미만'(계수 1.2)" in over_rate(110) and "'400% 이상'(계수 5.4)" in over_rate(600) and "초과율 0%" in over_rate(100)
    assert "넘지 않은" in over_rate(90)
    raw = law_situations._laws()["decree"]["annexes"]["별표4"]["text"]
    assert " ".join(k for _lo, _hi, k in OVER_RATE_BANDS) in re.sub(r"\s+", " ", raw)


def test_summary_answers_the_users_words_not_the_search_words():
    """반복형 에이전트는 사용자 말·지난 대화·검색어를 나눠 준다(12-11 실측: 검색어에 붙은 '신고 기한'에 답함)."""
    class Br:
        def __init__(self):
            self.calls = []

        def converse(self, **kw):
            self.calls.append(kw)
            return {"output": {"message": {"content": [{"text": "경고를 받습니다 [1]."}]}}, "usage": {"inputTokens": 1, "outputTokens": 1}}

    br = Br()
    DocSearch(FakeRt([hit(BODY)]), br, "KB1").search("측정자료 미전송 처분", question="측정자료 미전송 처분", asked="그건 어떤거야? 문 닫아야돼?",
                                                  history="- 사용자: 데이터 안 보내면? → 답: 행정처분 대상입니다")
    msg = br.calls[0]["messages"][0]["content"][0]["text"]
    assert "[사용자 질문]\n그건 어떤거야? 문 닫아야돼?" in msg and "[지난 대화]\n- 사용자: 데이터 안 보내면?" in msg and "[검색에 쓴 말]\n측정자료 미전송 처분" in msg
    assert "\n[질문]\n" not in msg


class DocRt(FakeRt):
    """필터에 문서 id가 있으면 그 문서 조각만 돌려준다(지목·상황 별표 검색)."""

    def retrieve(self, **kw):
        self.calls.append(kw)
        f = str(kw["retrievalConfiguration"]["vectorSearchConfiguration"].get("filter"))
        mine = [r for r in self.results if r["metadata"]["doc_id"] in f]
        return {"retrievalResults": mine or list(self.results)}


def test_named_document_comes_before_situation_chunks_and_is_not_pushed_out_by_the_cap():
    """규칙 ④(12-11 브리핑 #23): '시행령 별표 15'를 지목했는데 상황(exceed)을 잘못 고르면 그 별표 조각이 상한을 채워 별표 15가 빠졌다."""
    from app import docs_search

    fine = hit("별표 15 과태료의 부과기준 토. 변경신고를 하지 않은 경우 100 150 200", doc_id="air-decree_appx-15",
               law_name="대기환경보전법 시행령", title_ko="대기환경보전법 시행령 별표 15")
    big36 = hit("별표 36 행정처분기준 " + "가" * 9000, doc_id="air-rule_appx-36")
    big4 = hit("별표 4 초과부과금 " + "나" * 9000, doc_id="air-decree_appx-04")
    rt = DocRt([fine, big36, big4])
    br = FakeBr("과태료는 100만원입니다 [1].")
    q = "대기환경보전법 시행령 별표 15 과태료 부과 기준을 알려줘"
    DocSearch(rt, br, "KB1").search("시행령 별표 15 과태료 부과 기준", question=q, situations=["exceed"])
    context = br.calls[0]["messages"][0]["content"][0]["text"]
    assert "변경신고를 하지 않은 경우" in context
    assert context.index("변경신고를 하지 않은 경우") < context.index("별표 36 행정처분기준")
    assert docs_search.CAP_CHARS < 18000  # 상황 별표 두 개(1.8만 자)만으로 상한을 넘는 경우를 시험한다
