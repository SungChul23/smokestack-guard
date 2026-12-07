"""사업장 이름 조각 찾기(12-06): 통째로 못 찾으면 회사 이름을 건지고, 여럿이면 지역·지점 조각으로 좁힌다. 회사를 못 건지면 못 찾음(심한 오타)."""

import pytest

from app.site_names import match, parse

# 실제 사업장 이름(CleanSYS 공개 목록) 일부: 같은 회사 여러 곳·공공시설·영문 약칭
REAL = [parse(i, n, sido, gu) for i, (n, sido, gu) in enumerate([
    ("㈜포스코 광양제철소", "전라남도", "광양시"),
    ("㈜포스코 포항제철소", "경상북도", "포항시"),
    ("㈜포스코퓨처엠 광양화학사업부", "전라남도", "광양시"),
    ("에스케이하이닉스(주)이천스마트에너지센터", "경기도", "이천시"),
    ("에스케이하이닉스㈜ 청주1공장", "충청북도", "청주시"),
    ("㈜농심 부산공장", "부산광역시", "사하구"),
    ("㈜농심 안양공장", "경기도", "안양시"),
    ("부산패션칼라산업협동조합", "부산광역시", "서구"),
    ("고창군 생활폐기물 소각시설", "전북특별자치도", "고창군"),
    ("양양군생활폐기물소각시설", "강원특별자치도", "양양군"),
    ("통영에코파워(주)", "경상남도", "통영시"),
])]


def names(found):
    return [s.name for s in found]


def test_parse_splits_company_branch_and_region_clues():
    p = parse("1", "한국남동발전㈜분당발전본부", "경기도", "성남시")
    assert (p.company, p.branch) == ("한국남동발전", "분당발전본부") and {"분당", "성남", "경기"} <= p.clues
    assert parse("1", "양산시자원회수시설", "경상남도", "양산시").company == "양산시"  # 공공시설: 자기 주소의 시·군으로 시작하면 시·군이 회사
    assert parse("1", "대구공공시설관리공단 성서사업처", "대구광역시", "달서구").company == "대구공공시설관리공단"  # 주소에 없는 '…시'로 자르지 않는다
    assert parse("1", "서울시 중랑물재생센터", "서울특별시", "성동구").company == "서울시"
    assert parse("1", "SK에너지㈜하이닉스 이천지점").company == "에스케이에너지"  # 영문 약칭은 한글 표기로


@pytest.mark.parametrize(("text", "want_how", "want"), [
    ("광양 포스코", "clue", ["㈜포스코 광양제철소"]),  # 말 순서가 달라 통째로는 못 찾음 → 회사 + 지역 단서
    ("광양포스코", "clue", ["㈜포스코 광양제철소"]),  # 붙여 써도
    ("부산 농심", "clue", ["㈜농심 부산공장"]),  # '부산'이 다른 회사 이름(부산패션…)에도 있지만 회사 + 단서 점수로
    ("이천 하이닉스", "clue", ["에스케이하이닉스(주)이천스마트에너지센터"]),
    ("sk하이닉스", "whole", ["에스케이하이닉스(주)이천스마트에너지센터", "에스케이하이닉스㈜ 청주1공장"]),
    ("고창군 소각시설", "clue", ["고창군 생활폐기물 소각시설"]),
])
def test_match_finds_the_site_from_company_and_clue(text, want_how, want):
    how, found = match(text, REAL)
    assert how == want_how and names(found) == want


@pytest.mark.parametrize("text", ["동영에코파워", "포스킥", "포스ㅋ"])
def test_a_typo_in_the_company_name_is_not_found(text):
    """회사 이름 자체의 오타는 짐작하지 않는다(후보 없음 → 비교군)."""
    assert match(text, REAL) == ("none", [])


def test_a_typo_in_the_clue_keeps_the_company_candidates():
    how, found = match("광잉 포스코", REAL)  # 지역 조각 오타: 회사(포스코)만 맞은 후보를 보인다(포스코퓨처엠은 회사 이름이 다르다)
    assert how == "many" and names(found) == ["㈜포스코 광양제철소", "㈜포스코 포항제철소"]


def test_find_sites_falls_back_to_parts_only_when_the_whole_name_is_not_found(pgdb):
    from app.tools.core import PsycopgDb, find_sites

    db = PsycopgDb(pgdb.conn)
    assert sorted(r["site_id"] for r in find_sites(db, "가나")) == ["S1", "S5"]  # 통째로 찾히면 지금처럼
    assert [r["site_id"] for r in find_sites(db, "화성 가나에너지")] == ["S1"]
    assert [r["site_id"] for r in find_sites(db, "울산 마바제철")] == ["S3"]
    assert find_sites(db, "동영에너지") == []
    assert find_sites(db, "가나에너지 9") == []  # 끝의 맨 숫자는 굴뚝 번호(부르는 쪽이 떼어 다시 찾는다)


# 오타가 엉뚱한 사업장 하나로 가지 않게(12-06 표본 10,309개: 회사 오타 약 4,100개 중 엉뚱한 하나 약 390 → 24)
TRAP = REAL + [parse(f"t{i}", n, sido, gu) for i, (n, sido, gu) in enumerate([
    ("주식회사 에너지 전주((주)에코비트에너지 전주)", "전북특별자치도", "전주시"),
    ("(주)아리웰에너지", "경기도", "화성시"),
    ("㈜대덕그린에너지", "대전광역시", "대덕구"),
    ("㈜대성에코에너지센터", "경상북도", "포항시"),
    ("강릉에코파워(주)", "강원특별자치도", "강릉시"),
    ("화성 그린환경센터", "경기도", "화성시"),
    ("㈜알엠 화성공장", "경기도", "화성시"),
    ("㈜포스코퓨처엠", "경상북도", "포항시"),
    ("안성시자원회수시설", "경기도", "안성시"),
    ("㈜농심 안성공장", "경기도", "안성시"),
])]


@pytest.mark.parametrize("text", [
    "야리웰에너지",  # 업종 말('에너지')이 회사 이름인 사업장으로 가지 않는다
    "화성 얄엠",  # 지역 말('화성')이 회사 이름인 사업장으로 가지 않는다
    "포스코퓨처앰",  # 긴 이름 속 짧은 회사('포스코') + 설명 안 되는 나머지('퓨처앰')
    "안성 농슴",  # 지역 말('안성')만 맞고 나머지가 설명되지 않음
])
def test_a_typo_does_not_land_on_a_wrong_single_site(text):
    assert match(text, TRAP) == ("none", [])


def test_company_with_clue_beats_a_facility_named_after_the_place():
    _how, found = match("안성 농심", TRAP)
    assert names(found) == ["㈜농심 안성공장"]  # 지역 말이 회사 이름인 시설(안성시…)보다 회사 + 단서


# 대화·즐겨찾기와 잇기(12-06 결정 (가)): 후보 안에서만. 대화에 나온 곳 하나면 고르고, 즐겨찾기는 앞에만, 오타는 그 몇 곳하고만 견준다
from app.site_names import decide, near  # noqa: E402

BYID = {s.site_id: s for s in TRAP}
POSCO = [s.site_id for s in TRAP if s.company == "포스코"]  # 광양·포항


def test_a_candidate_seen_in_the_conversation_is_picked_and_a_favorite_only_goes_first():
    gw, ph = POSCO
    assert decide([gw, ph], [ph], []) == (ph, [gw, ph])
    assert decide([gw, ph], [], [ph]) == (None, [ph, gw])
    assert decide([gw, ph], ["관계없음"], []) == (None, [gw, ph])


def test_a_clue_in_the_question_beats_the_conversation():
    gw, ph = POSCO
    chosen, order = decide([gw, ph], [ph], [], "광얀 포스코", BYID)  # 지역 오타가 광양을 가리키는데 대화에는 포항: 고르지 않고 앞에만
    assert chosen is None and order[0] == ph
    assert decide([gw, ph], [ph], [], "포스코", BYID)[0] == ph  # 회사 이름만이면 대화의 포항


def test_a_typo_is_matched_only_against_the_conversation_and_favorite_sites():
    assert [s.name for s in near("포스킥", [BYID[i] for i in POSCO])][:1] == ["㈜포스코 광양제철소"]
    assert [s.name for s in near("통영에코파어", [BYID["10"]])] == ["통영에코파워(주)"]
    assert near("노원자워회수시설", [s for s in TRAP if s.name == "안성시자원회수시설"]) == []  # 흔한 꼬리만 닮은 것은 아니다


def test_resolve_scope_uses_the_conversation_site_among_candidates(pgdb):
    from app.tools.core import PsycopgDb
    from app.tools.plan_call import Ctx, Scope, resolve_scope

    db = PsycopgDb(pgdb.conn)
    now = __import__("datetime").datetime(2026, 12, 6, 10, 0)
    r = resolve_scope(Ctx(db, now), {"scope": "site_named", "name": "가나"}, "site_view", want="site")
    assert getattr(r, "status", "") == "needs_input"  # 가나에너지·가나화학
    r = resolve_scope(Ctx(db, now, recent=["S5"]), {"scope": "site_named", "name": "가나"}, "site_view", want="site")
    assert isinstance(r, Scope) and r.site_ids == ["S5"]
    r = resolve_scope(Ctx(db, now, recent=["S1"]), {"scope": "site_named", "name": "가나에너즤"}, "site_view", want="site")
    assert r.status == "needs_input" and "혹시" in r.needs["message"]
