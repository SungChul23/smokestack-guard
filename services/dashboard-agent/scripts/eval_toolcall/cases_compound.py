"""복합 질문(20문항): 묻는 것이 둘 이상이라 도구를 함께 불러야 한다. 부분마다 하나 이상 맞아야 정답(need_all).

2026-12-02 추가(C1~C3), 같은 날 20개로 늘림. 지금 구조·나눈 구조 비교(run_split_compare.py)에서 두 구조 모두 C1·C2를 틀렸다.
첫 결과만 따라 정해지는 질문('제일 높은 곳의 추이')은 넣지 않았다: 서버는 결과가 정상이면 모델을 다시 부르지 않기 때문이다.
"""

from cases import FAV, T
from cases import case as make_case

LAW = T("search_law")
NOW_VALUE = ["value", "stack_summary", "margin"]


def any_of(tools: list[str], **args) -> list[dict]:
    return [T(t, **args) for t in tools]


def compound(cid: str, q: str, parts: list[list[dict]], **kw) -> dict:
    return {**make_case(cid, "compound", q, [], **kw), "need_all": parts}


COMPOUND = [
    compound("C1", "포스코 광양제철소 92번 굴뚝 지금 초과야? 초과면 보고해야 해?", [any_of(NOW_VALUE, scope="stack_named"), [LAW]]),
    compound("C2", "어제 초과한 굴뚝 중에 값이 비어 있던 곳도 있어?",
             [[T("attention", condition="exceed", period="yesterday")], [T("reception", period="yesterday"), T("gaps", period="yesterday")]]),
    compound("C3", "대왕페이퍼 1번 굴뚝 3일째 안 들어오는데 언제부터 끊겼고 어떻게 해야 해?",
             [any_of(["last_ok", "gaps", "why_empty"], scope="stack_named"), [LAW]]),
    compound("C4", "한울화학 2번 굴뚝 지금 값이랑 최근 24시간 추이", [any_of(NOW_VALUE, name="한울화학"), [T("trend", name="한울화학")]]),
    compound("C5", "오늘 초과한 곳이랑 근접한 곳 둘 다 보여줘",
             [[T("attention", condition="exceed", period="today")], [T("attention", condition="near", period="today")]]),
    compound("C6", "어제 NOx 상위 3곳이랑 SOx 상위 3곳",
             [[T("rank", pollutant="nox", period="yesterday", top_n=3)], [T("rank", pollutant="sox", period="yesterday", top_n=3)]]),
    compound("C7", "가나에너지 1번 굴뚝 마지막 정상 수신 시각하고 오늘 빈 구간",
             [[T("last_ok", name="가나에너지")], [T("gaps", name="가나에너지", period="today"), T("why_empty", name="가나에너지", period="today")]]),
    compound("C8", "다라화학 굴뚝들 오늘 값 보여주고 사업장 주소도", [[T("site_view", name="다라화학")], [T("site_info", name="다라화학")]]),
    compound("C9", "S-OIL 온산공장 3번 굴뚝 기준까지 여유랑 오늘 최고값",
             [[T("margin", name="S-OIL"), T("value", name="S-OIL", measure="ratio")], [T("value", name="S-OIL", period="today", measure="max"), T("stack_summary", name="S-OIL")]]),
    compound("C10", "어제 초과한 굴뚝 목록이랑 초과하면 해야 하는 조치", [[T("attention", condition="exceed", period="yesterday")], [LAW]]),
    compound("C11", "측정기 점검 중일 때 자료는 어떻게 처리돼? 대왕페이퍼 1번 굴뚝은 지금 값 들어와?",
             [[LAW], any_of([*NOW_VALUE, "last_ok"], name="대왕페이퍼")]),
    compound("C12", "경기 지역 오늘 초과한 곳하고 미수신인 곳",
             [[T("attention", scope="region", region=["경기", "경기도"], condition="exceed", period="today")],
              [T("reception", scope="region", region=["경기", "경기도"], view="missing")]]),
    compound("C13", "화성그린에너지밸류 1번 굴뚝 NOx랑 SOx 지금 값",
             [any_of(NOW_VALUE, name="화성그린에너지밸류", pollutant="nox"), any_of(NOW_VALUE, name="화성그린에너지밸류", pollutant="sox")]),
    compound("C14", "즐겨찾기 사업장 중 초과한 곳 있는지랑 값 안 들어온 곳",
             [[T("attention", scope="favorites", condition="exceed")], [T("reception", scope="favorites", view="missing")]], fav=FAV),
    compound("C15", "한울화학 1번 굴뚝 이번 달 평균하고 지난달 평균",
             [[T("value", name="한울화학", period="month", measure="mean")], [T("value", name="한울화학", period="last_month", measure="mean")]]),
    compound("C16", "표준산소농도가 뭔지랑 대왕페이퍼 1번 굴뚝 지금 값", [[LAW], any_of(NOW_VALUE, name="대왕페이퍼")]),
    compound("C17", "가나에너지 1번 굴뚝에 상태 코드 4가 계속 뜨는데 무슨 뜻이고 빈 구간은 언제야",
             [[T("status_help")], [T("gaps", name="가나에너지"), T("why_empty", name="가나에너지")]]),
    compound("C18", "다라화학 3번 굴뚝 어제 값 비어 있던 구간이랑, 이런 경우 보고 의무가 있는지",
             [[T("gaps", name="다라화학", period="yesterday"), T("why_empty", name="다라화학", period="yesterday")], [LAW]]),
    compound("C19", "전국 지금 초과 굴뚝이랑 수신률 낮은 굴뚝", [[T("attention", condition="exceed", period="latest")], [T("reception", view="rate")]]),
    compound("C20", "S-OIL 온산공장 사업장 정보랑 그 사업장 굴뚝들 어제 평균",
             [[T("site_info", name="S-OIL")], [T("site_view", name="S-OIL", period="yesterday", measure="mean")]]),
]

assert len(COMPOUND) == 20 and len({c["id"] for c in COMPOUND}) == 20
