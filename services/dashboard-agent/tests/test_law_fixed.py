"""법령 카드의 고정 답: 근거 인용이 실제 원문에 있는지, 모델·검색 없이 답하는지, 앞 300자에 핵심이 있는지."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import get_conn
from app.main import app, get_bedrock, get_docs
from app.tools.law_cards import CENTER, DEVICES, FAQ
from app.tools.law_fixed import FIXED, fixed_answer, resolve_key, texts_of

LAW_DIR = Path(__file__).resolve().parents[3] / "specs" / "d-analytics" / "319-agent-knowledge-intake" / "law"
SQUASH = re.compile(r"\s+")


def _squash(text: str) -> str:
    return SQUASH.sub("", text)


def test_every_fixed_card_choice_has_a_fixed_answer():
    assert {k[1] for k in FIXED if k[0] == "devices"} == set(DEVICES)  # 폼의 선택지와 고정 답이 1:1
    assert {k[1] for k in FIXED if k[0] == "center_rule"} == set(CENTER)
    for faq in FAQ:  # 자주 묻는 법령은 5개 모두 답이 있다(3개는 이미 만든 답을 쓴다)
        assert resolve_key(("law_faq", faq)) in FIXED, faq
    assert {k[1] for k in FIXED if k[0] == "law_faq"} == {"report", "penalty"}  # 새로 쓴 것은 두 개뿐


@pytest.mark.skipif(not LAW_DIR.exists(), reason="원문 폴더(spec 319)가 없는 환경(저장소에 올리지 않는다)")
@pytest.mark.parametrize("key", sorted(FIXED), ids=lambda k: "/".join(k))
def test_each_quote_is_in_the_source_file(key):
    cache: dict[str, str] = {}
    for b in FIXED[key]["basis"]:
        path = LAW_DIR / b["file"]
        assert path.exists(), f"근거 파일이 없습니다: {b['file']}"
        cache.setdefault(b["file"], _squash(path.read_text(encoding="utf-8")))
        assert _squash(b["quote"]) in cache[b["file"]], f"원문에 없는 인용: {b['source']} → {b['quote'][:50]}"


@pytest.mark.parametrize("key", sorted(FIXED), ids=lambda k: "/".join(k))
def test_answer_shape(key):
    item = FIXED[key]
    assert item["basis"] and len(item["basis"]) >= 3
    first = item["text"].split("\n")[0]
    assert len(first) <= 300, "핵심 문단은 300자 안에 끝나야 한다(직전 대화로 모델에 넘어가는 길이)"
    assert "참고용이고 법적 효력이 없습니다" in item["text"]


KEY_TERMS = {  # 모든 변형 문장에 있어야 하는 핵심어(사실이 빠지거나 바뀌지 않았는지)
    ("devices", "precision"): ["최초", "국립환경과학원장", "30일 전부터 30일 후까지", "2013년 1월 1일 이후", "1차 2년, 2차 2년, 3차 이후 1년"],
    ("devices", "type_approval"): ["기후에너지환경부장관", "이산화황·질소산화물·염화수소·불화수소·암모니아·일산화탄소·이산화탄소·메탄·산소·먼지", "유속자동측정기", "정도검사"],
    ("devices", "attach"): ["별표 3", "10,000표준세제곱미터", "50메가와트", "40톤", "먼지·질소산화물·황산화물"],
    ("devices", "calibration"): ["대기오염공정시험기준", "정도검사", "관제센터에 상시 전송", "국가표준기본법", "3년 이상"],
    ("center_rule", "exceed_time"): ["30분 평균치", "연속 3회 이상 또는 1주 8회 이상(일산화탄소는 연속 3회 이상)", "기준초과 인정시간", "통지"],
    ("center_rule", "invalid"): ["유효자료", "무효자료", "별표 1", "대체자료"],
    ("center_rule", "publish"): ["사업장 소재지", "배출구별 30분 평균치", "별표 2", "보수중", "기기점검", "측정자료 확인중", "미수신"],
    ("center_rule", "avg30"): ["매시 정각부터 30분까지", "매시 30분부터 다음 시 정각까지", "5분마다", "산술평균", "유효자료"],
    ("law_faq", "report"): ["시행규칙", "관제센터", "전산처리", "통지", "처분에서 제외"],
    ("law_faq", "penalty"): ["개선명령", "조업정지", "허가취소 또는 폐쇄", "연속 3회 이상 또는 1주 8회 이상(일산화탄소는 연속 3회 이상)", "초과부과금"],
}


@pytest.mark.parametrize("key", sorted(FIXED), ids=lambda k: "/".join(k))
def test_five_variants_say_the_same_thing(key):
    texts = texts_of(key)
    assert len(texts) == 5 and len(set(texts)) == 5, "변형은 5가지이고 서로 달라야 한다"
    nums = [sorted(re.findall(r"\d[\d,]*", t.split("\n")[0])) for t in texts]
    assert all(n == nums[0] for n in nums), f"변형마다 숫자가 달라졌습니다: {nums}"
    for t in texts:
        first, _, rest = t.partition("\n")
        assert len(first) <= 300
        for term in KEY_TERMS[key]:
            assert term in first, f"핵심어가 빠졌습니다: {term}"
        assert rest == FIXED[key]["text"].partition("\n")[2]  # 사실이 담긴 목록은 모든 변형이 똑같다


def test_the_pick_is_random_among_the_variants_and_testable():
    seen = {fixed_answer("devices", {"subject": "attach"}).summary["text"] for _ in range(200)}
    assert len(seen) == 5  # 200번이면 5가지가 모두 나온다(우연히 안 나올 확률은 무시할 만큼 작다)
    first = fixed_answer("devices", {"subject": "attach"}, pick=lambda xs: xs[0]).summary["text"]
    assert first == FIXED[("devices", "attach")]["text"]


def test_precision_answer_states_both_tables_with_the_acquisition_date_rule():
    text = FIXED[("devices", "precision")]["text"]
    assert "2013년 1월 1일 이후" in text and "1차 2년, 2차 2년, 3차 이후 1년" in text  # 별표 7(2013-01-01 이후 취득)
    assert "2013년 1월 1일 이전" in text and "정도검사주기 1년, 최초 정도검사 2년" in text  # 별표 7의1(이전 취득)


def test_fixed_answer_only_for_known_choices():
    assert fixed_answer("devices", {"subject": "precision"}) is not None
    assert fixed_answer("devices", {"subject": "nope"}) is None
    assert fixed_answer("term", {"query": "x"}) is None


class _Boom:
    def search(self, *a, **k):
        raise AssertionError("고정 답인데 검색을 불렀습니다")


class _NoModel:
    def converse(self, **_kw):
        raise AssertionError("고정 답인데 모델을 불렀습니다")


CARD_CHOICES = [("devices", "subject", s) for s in sorted(DEVICES)] + [("center_rule", "subject", s) for s in sorted(CENTER)] + [("law_faq", "faq", s) for s in sorted(FAQ)]


@pytest.mark.parametrize("card,slot,subject", CARD_CHOICES, ids=lambda x: str(x))
def test_card_route_answers_without_search_or_model(card, slot, subject, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    app.dependency_overrides[get_conn] = lambda: None
    app.dependency_overrides[get_docs] = lambda: _Boom()
    app.dependency_overrides[get_bedrock] = lambda: _NoModel()
    try:
        body = TestClient(app).post("/agent/card", json={"plan": {"card": card, "args": {slot: subject}}}).json()
    finally:
        app.dependency_overrides.clear()
    assert body["result"]["status"] == "ok" and body["result"]["rows"] and body["text"] in texts_of((card, subject))
