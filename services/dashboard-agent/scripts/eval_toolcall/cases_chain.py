"""이어 보기·전체 상태·상대 날짜(2026-12-03 추가, 20문항).

- 이어 보기(then): 목록을 봐야 대상이 정해지는 질문은 목록 도구에 then 칸을 넣어 한 번에 부른다(프롬프트 규칙 7).
- 전체 상태: 대상도 선택도 없이 '지금 괜찮아?'는 되묻지 않고 전국 초과·근접·미수신을 함께 부른다(규칙 4).
- 상대 날짜: [현재 시각] 2026-11-26(목) 기준으로 모델이 date를 계산한다(정규식 날짜 해석은 만들지 않는다).
"""

from cases import T
from cases import case as make_case

DARA = {"q": "다라화학 1번 굴뚝 지금 NOx", "tool": "value", "args": {"scope": "stack_named", "name": "다라화학 1번", "period": "latest"}, "result": "다라화학㈜ 굴뚝 1 NOx 30.00 ppm(기준의 60.0%)"}


def chain(cid, q, ok, **kw):
    return make_case(cid, "chain", q, ok, **kw)


def status_all(cid, q, **kw):
    parts = [[T("attention", condition="exceed")], [T("attention", condition="near")], [T("reception", view="missing")]]
    return {**make_case(cid, "status", q, [], **kw), "need_all": parts}


def rel(cid, q, ok):
    return make_case(cid, "reldate", q, ok)


CHAIN = [
    # ── 이어 보기 ──────────────────────────────────────────
    chain("T01", "어제 NOx 제일 높은 곳의 24시간 추이 보여줘", [T("rank", period="yesterday", then={"tool": "trend"})]),
    chain("T02", "어제 NOx 1위 굴뚝 기준까지 여유는?", [T("rank", period="yesterday", then={"tool": "margin"})]),
    chain("T03", "어제 SOx 가장 높았던 굴뚝 지금 상태 요약해줘", [T("rank", pollutant="sox", period="yesterday", then={"tool": "stack_summary"})]),
    chain("T04", "경기 지역 어제 NOx 1등 굴뚝의 지난달 평균", [T("rank", scope="region", region=["경기", "경기도"], period="yesterday", then={"tool": "value", "period": "last_month", "measure": "mean"})]),
    chain("T05", "어제 NOx 높은 순 3위 굴뚝 마지막 정상 수신 시각", [T("rank", period="yesterday", then={"tool": "last_ok", "pick": 3})]),
    chain("T06", "어제 NOx 2위 굴뚝 추이도 보여줘", [T("rank", period="yesterday", then={"tool": "trend", "pick": 2})]),
    chain("T07", "오늘 기준에 제일 가까운 굴뚝 추이 보여줘", [T("attention", condition="near", period="today", then={"tool": "trend"}), T("rank", period="today", then={"tool": "trend"})]),
    chain("T08", "지금 값이 안 들어오는 굴뚝 중 첫 번째 거 마지막 정상 수신은 언제야", [T("reception", view="missing", then={"tool": "last_ok"})]),
    # 이어 보기가 아닌 것: then을 넣지 않는다
    chain("T09", "어제 NOx 제일 높은 곳 5곳", [T("rank", period="yesterday", top_n=5, then=None)]),
    chain("T10", "포스코 광양제철소 92번 굴뚝 24시간 추이", [T("trend", scope="stack_named", name="포스코", then=None)]),
    # ── 전체 상태(대상·선택 없음) ──────────────────────────
    status_all("S01", "지금 괜찮아?"),
    status_all("S02", "전체 상황 어때?"),
    status_all("S03", "이상 없어?"),
    make_case("S04", "status", "지금 괜찮아?", [T("stack_summary", scope="stack_named", name="다라화학"), T("value", scope="stack_named", name="다라화학")], prev=DARA),
    # ── 상대 날짜(2026-11-26 목요일) ────────────────────────
    rel("R01", "그저께 다라화학 1번 굴뚝 NOx 평균", [T("value", name="다라화학", period="date", date="2026-11-24", measure="mean")]),
    rel("R02", "3일 전 가나에너지 1번 굴뚝 NOx 최댓값", [T("value", name="가나에너지", period="date", date="2026-11-23", measure="max")]),
    rel("R03", "지난주 화요일 대왕페이퍼 1번 굴뚝 SOx 평균", [T("value", name="대왕페이퍼", pollutant="sox", period="date", date="2026-11-17", measure="mean")]),
    rel("R04", "이번 주 월요일 NOx 제일 높았던 굴뚝 5곳", [T("rank", period="date", date="2026-11-23", top_n=5)]),
    rel("R05", "11월 5일 화성그린에너지밸류 1번 굴뚝 NOx 최댓값", [T("value", name="화성그린에너지밸류", period="date", date="2026-11-05", measure="max")]),
    rel("R06", "어제 다라화학 1번 굴뚝 NOx 평균", [T("value", name="다라화학", period="yesterday", measure="mean")]),
]

assert len(CHAIN) == 20 and len({c["id"] for c in CHAIN}) == 20
