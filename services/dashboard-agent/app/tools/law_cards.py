"""법령 도구 7개(배출허용기준·위반처분·측정기기 관리·관제센터 규정·조문 원문·용어·자주 묻는 법령)의 칸을 문서 검색 요청으로 바꾼다.

화면 카드와의 관계(app/catalog/cards.json): limits·penalty·law_text·term은 같은 이름의 카드, devices·center_rule·law_faq는 '규정 바로 보기(rules_quick)' 카드가 주제에 따라 나눠 부른다.

카드 폼의 값(고른 주제·입력한 말)을 검색어와 질문 문장으로 바꿀 뿐이다. 모델이 도구를 고르는 일은 없고, 검색·요약은 `search_law`와 같은 길(app/chat.py `_search_law`)로 한다.
카탈로그가 만드는 칸이 ALLOWED 안에 드는지는 tests/test_catalog.py가 모든 카드·경로를 돌며 확인한다.
"""

from __future__ import annotations

from dataclasses import dataclass

POLLUTANT_KO = {"nox": "질소산화물", "sox": "황산화물", "dust": "먼지", "hcl": "염화수소", "hf": "불화수소", "nh3": "암모니아", "co": "일산화탄소"}

DEVICES = {
    "precision": ("정도검사 주기와 절차", "측정기기 정도검사는 얼마나 자주, 어떻게 받나"),
    "type_approval": ("형식승인 대상과 절차", "형식승인을 받아야 하는 측정기기와 절차는"),
    "attach": ("굴뚝 자동측정기기 부착 대상 사업장", "굴뚝 자동측정기기를 부착해야 하는 사업장은"),
    "calibration": ("측정기기 교정 점검 기준", "측정기기 교정과 점검 기준은"),
}
CENTER = {
    "exceed_time": ("초과로 인정하는 시간 관제센터 규정", "관제센터 규정에서 초과로 인정하는 시간 기준은"),
    "invalid": ("무효자료 대체자료 생성 기준", "무효 자료와 대체 자료는 어떻게 정해지나"),
    "publish": ("측정자료 전송 공개 처리 요령", "측정자료는 어떻게 전송·공개되나"),
    "avg30": ("30분 평균치 정의", "30분 평균치는 어떻게 정의되나"),
}
LAWS = {"act": "대기환경보전법", "decree": "대기환경보전법 시행령", "rule": "대기환경보전법 시행규칙", "center": "굴뚝 원격감시체계 관제센터 규정", "notice": "환경측정기기의 형식승인·정도검사 등에 관한 고시", "fee": "가격변동지수 및 부과금 산정지수 고시"}
FAQ = {
    "report": "초과하면 바로 보고해야 하나",
    "penalty": "초과하면 처분은 어떻게 되나",
    "precision": "정도검사는 얼마나 자주 받나",
    "invalid": "측정자료가 무효 처리되는 기준은",
    "exceed_time": "초과로 인정하는 시간 기준은",
}
TIMES = {"any": "", "1": "1차 위반", "2": "2차 위반", "3": "3차 이상 위반"}

# 카드별로 받는 칸(모르는 칸은 거절한다)
ALLOWED = {
    "limits": {"pollutant", "topic"},
    "penalty": {"query", "times"},
    "devices": {"subject"},
    "center_rule": {"subject"},
    "law_text": {"law", "ref", "view"},
    "term": {"query"},
    "law_faq": {"faq"},
}
LAW_CARDS = frozenset(ALLOWED)


@dataclass(frozen=True)
class LawRequest:
    query: str  # 검색어(한국어 구)
    question: str  # 요약 모델에 주는 질문 문장(문서를 지목했는지 읽는 데도 쓴다)
    pollutant: str | None = None


def law_request(card: str, args: dict) -> LawRequest | str:
    """카드 폼 값 → 검색 요청. 사용자에게 보일 오류 문장(str)을 돌려줄 수 있다."""
    unknown = set(args) - ALLOWED[card]
    if unknown:
        return f"이 카드가 받지 않는 칸입니다: {', '.join(sorted(unknown))}"
    text = lambda k: str(args.get(k) or "").strip()  # noqa: E731
    if card == "limits":
        pol = text("pollutant") or "nox"
        if pol not in POLLUTANT_KO:
            return "물질을 다시 선택해 주십시오."
        topic = text("topic")
        return LawRequest(f"배출허용기준 {topic}".strip(), f"{POLLUTANT_KO[pol]} 배출허용기준은 얼마인가 {topic}".strip(), pol)
    if card == "penalty":
        what = text("query")
        if not what:
            return "어떤 위반인지 입력해 주십시오."
        times = text("times") or "any"
        if times not in TIMES:
            return "위반 횟수를 다시 선택해 주십시오."
        extra = TIMES[times]
        return LawRequest(f"{what} 행정처분 과태료 {extra}".strip(), f"{what}을(를) 위반하면 {extra} 처분은 어떻게 되나".replace("  ", " "))
    if card in ("devices", "center_rule"):
        table = DEVICES if card == "devices" else CENTER
        sub = text("subject")
        if sub not in table:
            return "주제를 다시 선택해 주십시오."
        q, question = table[sub]
        return LawRequest(q, question)
    if card == "law_text":
        law, ref, view = text("law"), text("ref"), text("view") or "text"
        if law not in LAWS:
            return "법령을 다시 선택해 주십시오."
        if not ref:
            return "별표나 조를 입력해 주십시오. 예: 별표 8, 제32조"
        if view not in ("text", "effective"):
            return "보기를 다시 선택해 주십시오."
        what = "원문" if view == "text" else "시행일 개정 이력"
        return LawRequest(f"{LAWS[law]} {ref} {what}", f"{LAWS[law]} {ref} {what}을(를) 알려 달라")
    if card == "term":
        word = text("query")
        if not word:
            return "용어를 입력해 주십시오."
        return LawRequest(f"{word} 뜻 정의", f"{word}은(는) 무슨 뜻인가")
    faq = text("faq")
    if faq not in FAQ:
        return "질문을 다시 선택해 주십시오."
    return LawRequest(FAQ[faq], FAQ[faq] + "?")
