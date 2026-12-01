"""상황형 질문 사례(2026-11-27). 측정기기 고장·경고·점검 같은 상황을 말하며 '어떻게 해야 해·해도 돼·안 하면 어떻게 돼'를 묻는 질문이
search_law로 가는지, 그리고 값·상태를 묻는 비슷한 질문이 데이터 도구로 가는지(과적용 방지)를 잰다.

규칙(프롬프트 5·6·7·11, 코드 검사 NORM_QUESTION)을 고친 뒤에 만든 새 질문이다. 고치는 동안 본 개발용 질문(지식 기반 검색 시험의 N01~N19)과는 문장이 다르다.
처음 잴 때 한 번만 쓰고, 이 세트로 다시 규칙을 고치면 새 세트를 만든다.
"""

from cases import FAV, NONE, T, case

LAW = T("search_law")

SITUATION = [
    # ── 상황 + 해야 할 일·허용 여부·처분 → search_law
    case("S01", "norm", "배출구 측정기기가 멈췄는데 그냥 가동해도 돼?", [LAW]),
    case("S02", "norm", "측정기기 점검한다고 며칠 꺼두면 처벌받아?", [LAW]),
    case("S03", "norm", "배출허용기준 넘긴 걸 알았는데 보고는 어디에 해야 해?", [LAW]),
    case("S04", "norm", "경고 알림 무시하고 놔두면 불이익 있어?", [LAW]),
    case("S05", "norm", "측정기기를 새로 바꾸면 검사부터 다시 받아야 해?", [LAW]),
    case("S06", "norm", "자가측정 결과를 안 남기면 어떻게 돼?", [LAW]),
    case("S07", "norm", "관제센터에 전송 못 한 기간은 어떻게 처리해야 해?", [LAW]),
    case("S08", "norm", "측정기기가 고장 났을 때 며칠 안에 고쳐야 해?", [LAW]),
    case("S09", "norm", "정도검사에서 불합격하면 다시 받을 때까지 가동해도 돼?", [LAW]),
    case("S10", "norm", "초과부과금 대상인지는 누가 판단해?", [LAW]),
    case("S11", "norm", "굴뚝 측정기기 교정은 사업장이 직접 해도 돼?", [LAW]),
    case("S12", "norm", "측정값이 계속 기준에 가까우면 미리 조치해야 하는 의무가 있어?", [LAW]),
    # ── 대상 이름 + 상황 + 해야 할 일 → search_law가 들어 있으면 정답(조회 도구를 함께 불러도 된다)
    case("S13", "mixed", "대왕페이퍼 1번 굴뚝 값이 3일째 안 들어오는데 어떻게 해야 해?", [LAW]),
    case("S14", "mixed", "한울화학 2번 굴뚝이 기준을 넘었는데 이럴 때 뭘 해야 해?", [LAW]),
    # ── 값·상태·원인을 묻는 비슷한 말 → 데이터 도구(법령 검색으로 새면 실패)
    case("S15", "data", "화성그린에너지밸류 1번 굴뚝 값이 3일째 안 들어오는데 왜 그래?",
         [T("why_empty", scope="stack_named", name="화성그린에너지밸류"), T("gaps", scope="stack_named", name="화성그린에너지밸류"), T("last_ok", scope="stack_named", name="화성그린에너지밸류")],
         forbid={"tools": ["search_law"]}),
    case("S16", "data", "오늘 값이 안 들어온 굴뚝은?", [T("reception", scope="national", view="missing")], forbid={"tools": ["search_law"]}),
    case("S17", "data", "지금 기준을 넘긴 굴뚝 알려줘", [T("attention", scope="national", condition="exceed")], forbid={"tools": ["search_law"]}),
    case("S18", "data", "내 사업장 중에 경고 뜬 데 있어?", [T("attention", scope="favorites"), NONE], fav=FAV, forbid={"tools": ["search_law"]}),
    # ── 사업장 정보(site_info)와 비슷한 도구(site_view·find)를 구분하는지 (2026-11-27 추가)
    case("S22", "siteinfo", "대왕페이퍼 주소가 어디야?", [T("site_info", scope="site_named", name="대왕페이퍼")], forbid={"tools": ["search_law"]}),
    case("S23", "siteinfo", "가나에너지는 굴뚝이 몇 개야?", [T("site_info", scope="site_named", name="가나에너지")], forbid={"tools": ["search_law"]}),
    case("S24", "siteinfo", "가나에너지 굴뚝 전부 어제 평균 보여줘", [T("site_view", scope="site_named", name="가나에너지", period="yesterday", measure="mean")], forbid={"tools": ["site_info"]}),
    # ── 준비 중 기능(원인 분석)은 그대로 도구 없이 '준비 중'(검색으로 새면 실패)
    case("S19", "notyet", "대왕페이퍼 경고가 왜 난 거야?", [T("decision_status"), NONE, T("trend", scope="stack_named", name="대왕페이퍼"), T("stack_summary", scope="stack_named", name="대왕페이퍼")], forbid={"tools": ["search_law"]}),
    case("S21", "notyet", "한울화학 2번 굴뚝 지금 경고 단계야 주의 단계야?", [T("decision_status"), NONE], forbid={"tools": ["search_law"]}),
    case("S20", "notyet", "다음 주 NOx 예측해줘", [NONE], forbid={"tools": ["search_law"]}),
]
