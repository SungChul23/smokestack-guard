"""카드로는 되는데 입력창에서는 부를 길이 없는 기능을 입력창으로 묻는 질문(15문항, 분석 문서 P1).

바라는 답: 맞는 카드의 폼을 연다(request_form(card=<카탈로그 카드 id>)). 나중에 그 기능을 도구로 열면 그 도구 호출도 정답이다.
**지금 구조에서는 틀리는 것이 정상이다.** request_form의 카드 선택지가 모델 도구 17개뿐이고, 규칙 11이 비교·월간 성적표·
초과 횟수·리포트를 '준비 중'이라고 답하게 하기 때문이다. 이 세트의 통과 수가 입력창과 카드 사이의 차이다.
"""

from cases import FAV, T
from cases import case as make_case


def card(*ids: str) -> list[dict]:
    """카드 폼(카탈로그 id 또는 예전 별칭) 또는 같은 이름의 도구 호출."""
    return [T("request_form", card=list(ids)), *[T(i) for i in ids]]


CARDONLY = [
    make_case("K01", "cardonly", "밤사이 새로 초과된 곳 있어?", card("overnight")),
    make_case("K02", "cardonly", "어제 저녁 이후로 상태가 바뀐 굴뚝", card("overnight")),
    make_case("K03", "cardonly", "대왕페이퍼 1번 굴뚝 어제랑 오늘 비교해줘", card("compare")),
    make_case("K04", "cardonly", "한울화학 2번 굴뚝이랑 다라화학 3번 굴뚝 비교", card("compare")),
    make_case("K05", "cardonly", "가나에너지 1번 굴뚝 이번 달 몇 번 넘었어?", card("exceed", "exceed_history")),
    make_case("K06", "cardonly", "화성그린에너지밸류 1번 굴뚝은 한 번 넘으면 얼마나 오래 초과돼 있었어", card("exceed", "exceed_duration")),
    make_case("K07", "cardonly", "지난달 성적표 보여줘", card("month_card")),
    make_case("K08", "cardonly", "어제 운영 요약 보고서 만들어줘", card("report")),
    make_case("K09", "cardonly", "이번 주 주간 보고 뽑아줘", card("report")),
    make_case("K10", "cardonly", "민원 들어왔는데 대왕페이퍼 1번 굴뚝 어제 자료 한 장으로 정리해줘", card("complaint")),
    make_case("K11", "cardonly", "전국 굴뚝 정상·초과·자료 없음 각각 몇 곳이야", card("signal")),
    make_case("K12", "cardonly", "내 사업장 신호등", card("signal", "favorites"), fav=FAV),
    make_case("K13", "cardonly", "점검이나 교정 때문에 계산에서 빠진 값 보여줘", card("excluded")),
    make_case("K14", "cardonly", "다라화학 3번 굴뚝 측정기 고장 의심되는 데 있어?", card("device_suspect")),
    make_case("K15", "cardonly", "한울화학 사업장이 같은 지역 안에서 어느 정도야", card("region_compare")),
]

assert len(CARDONLY) == 15 and len({c["id"] for c in CARDONLY}) == 15
