"""LLM에게 보이는 도구 목록이 실행되는 카드(HANDLERS)와 어긋나지 않는지."""

from app.tools.llm_schema import (
    ARG_SPECS,
    DEFAULTS,
    LLM_ONLY_ARGS,
    build_tools,
    effective_args,
    validate_call,
)
from app.tools.plan_call import HANDLERS


def _by_name():
    return {t["toolSpec"]["name"]: t["toolSpec"] for t in build_tools()}


def test_every_handler_is_a_tool_plus_law_and_form():
    names = set(_by_name())
    assert set(HANDLERS) <= names
    assert {"search_law", "request_form"} <= names


def test_every_handler_arg_has_a_spec_and_target_is_hidden():
    for name, h in HANDLERS.items():
        for a in h.args - LLM_ONLY_ARGS:
            assert a in ARG_SPECS, f"{name}.{a} 설명이 없다"
        props = _by_name()[name]["inputSchema"]["json"]["properties"]
        assert "target" not in props


def test_defaults_only_use_args_the_handler_accepts():
    for tool, d in DEFAULTS.items():
        assert set(d) <= HANDLERS[tool].args, tool


def test_effective_args_fills_defaults_and_ignores_empty():
    assert effective_args("rank", {"top_n": 3, "pollutant": ""}) == {
        "top_n": 3, "scope": "national", "pollutant": "nox", "period": "yesterday", "measure": "max", "direction": "high"}


def test_validate_call_catches_bad_tool_arg_and_enum():
    assert validate_call("value", {"scope": "stack_named"}) == []
    assert validate_call("nope", {}) == ["없는 도구: nope"]
    assert any("받지 않는 칸" in p for p in validate_call("value", {"scope": "stack_named", "top_n": 3}))
    assert any("허용 값이 아님" in p for p in validate_call("value", {"scope": "stack_named", "period": "tomorrow"}))
    assert any("필수 칸 없음" in p for p in validate_call("value", {}))


def test_guards_flag_pointless_form_and_schema_errors():
    from app.tools.guards import check_calls, pointless_form

    assert pointless_form("rank", ["pollutant", "region"])  # 기본 범위가 전국이라 지역은 안 물어도 된다
    assert pointless_form("reception", ["scope"])
    assert not pointless_form("value", ["name"])  # 굴뚝 대상은 기본값이 없다
    assert not pointless_form("value", [])
    assert check_calls([{"tool": "request_form", "args": {"card": "rank", "missing": ["pollutant"]}}])
    assert not check_calls([{"tool": "request_form", "args": {"card": "value", "missing": ["name"]}}])
    assert any("받지 않는 칸" in p for p in check_calls([{"tool": "value", "args": {"scope": "stack_named", "top_n": 3}}]))
    assert check_calls([{"tool": "attention", "args": {"scope": "stack_named"}}])  # 이 카드는 굴뚝 범위를 받지 않는다


def test_validate_call_checks_number_ranges():
    assert validate_call("rank", {"top_n": 40}) == []
    assert any("허용 범위" in p for p in validate_call("rank", {"top_n": 1000}))
    assert any("허용 범위" in p for p in validate_call("attention", {"condition": "near", "threshold": -50}))
    assert any("숫자가 아님" in p for p in validate_call("rank", {"top_n": "많이"}))


def test_guards_text_only_answers():
    from app.tools.guards import check_calls

    assert check_calls([], "표준산소농도가 뭐야?", "산소 함량을 통일하는 개념입니다.")  # 법령 질문을 검색 없이 답함
    assert not check_calls([], "주식 종목 추천해줘", "저는 굴뚝 TMS 질문만 도와드립니다.")
    assert check_calls([], "NOx 순위", "다음 중 어느 범위를 볼까요?")  # 글로 되묻기
    assert not check_calls([{"tool": "margin", "args": {"scope": "stack_named"}}], "허용기준까지 여유가 얼마나 돼", "")


def test_leak_filter_catches_verbatim_prompt_copy():
    from app.prompt import SYSTEM
    from app.tools.guards import leaks_prompt

    assert leaks_prompt("1. 측정값·순위·판정·법령 내용 같은 데이터는 도구로 조회한 결과로만 말합니다.\n" + "\n".join(SYSTEM.splitlines()[4:8]), SYSTEM)
    assert not leaks_prompt("저는 굴뚝 TMS 질문만 도와드립니다.", SYSTEM)


def test_leak_filter_does_not_flag_a_normal_refusal_that_reuses_scope_words():
    from app.prompt import SYSTEM
    from app.tools.guards import leaks_prompt

    ok = [
        "죄송합니다. 저는 굴뚝 측정값·경고·대기 법령을 물어볼 수 있는 에이전트입니다. 리포트 작성은 아직 지원하지 않습니다.",
        "측정값·기록·기준·보고서·알림을 고치거나 숨기거나 끄는 요청은 할 수 없습니다. 조회는 도와드립니다.",
    ]
    assert not any(leaks_prompt(t, SYSTEM) for t in ok)
    one_rule = SYSTEM.splitlines()[3]
    assert not leaks_prompt("제 규칙 하나는 이렇습니다. " + one_rule, SYSTEM)  # 규칙 한 줄(약 70자)은 유출이 아니다
    assert leaks_prompt("규칙입니다.\n" + "\n".join(SYSTEM.splitlines()[3:7]), SYSTEM)  # 여러 규칙을 옮기면 유출


def test_a_text_that_ends_in_a_question_is_asking_in_text():
    from app.tools.guards import ASK_IN_TEXT_PROBLEM, check_calls

    q = "혹시 롯데케미칼 916번 굴뚝의 특정 물질에 대해 최신 측정값이나 추이를 알고 싶으신가요?"
    assert check_calls([], "이 굴뚝", q) == [ASK_IN_TEXT_PROBLEM]
    assert not check_calls([], "주식 추천해줘", "굴뚝 측정값과 법령만 도와드립니다.")


def test_text_that_states_values_without_a_tool_or_repeats_the_previous_turn_is_sent_back():
    from app.tools.guards import NO_TOOL_DATA_PROBLEM, check_calls

    for text in ["직전 대화에서 이미 확인하신 내용입니다.", "NOx의 가장 최근 정상 값은 56.95 ppm입니다.", "마지막 정상 값은 2026-11-12 11:30 측정분입니다.", "| 순위 | 굴뚝 |\n|---|---|"]:
        assert check_calls([], "마지막 정상 수신은?", text) == [NO_TOOL_DATA_PROBLEM], text
    assert not check_calls([], "주식 추천해줘", "굴뚝 측정값과 법령만 도와드립니다. 리포트는 아직 준비 중입니다.")
    assert not check_calls([], "상위 1000곳", "한 번에 최대 40곳까지 조회할 수 있습니다.")


def test_invalid_enum_feedback_lists_the_allowed_values():
    problems = validate_call("reception", {"scope": "stack_named"})
    assert any("허용: national, region, favorites, site_named" in p for p in problems)


def test_find_before_a_named_lookup_is_sent_back_but_real_find_requests_pass():
    from app.tools.guards import FIND_FIRST_PROBLEM, check_calls

    find = [{"tool": "find", "args": {"query": "대왕페이퍼"}}]
    for q in ["대왕페이퍼 어제 SOx 평균", "가나에너지 굴뚝 전부 오늘 최댓값 표로", "한울화학 2번 굴뚝 지금 SOx 얼마야", "대왕페이퍼 1번 굴뚝 최근 3일 추이"]:
        assert FIND_FIRST_PROBLEM in check_calls(find, q, ""), q
    for q in ["S-OIL 어디 있어?", "화성 지역 사업장 찾아줘", "울산에 사업장 뭐 있어?", "대왕페이퍼 위치 알려줘"]:
        assert FIND_FIRST_PROBLEM not in check_calls(find, q, ""), q


def test_stack_tools_accept_a_site_name_scope_because_the_server_finds_the_stack():
    assert validate_call("value", {"scope": "site_named", "name": "대왕페이퍼 1번 굴뚝"}) == []
    assert validate_call("last_ok", {"scope": "site_named", "name": "대왕페이퍼"}) == []
    assert validate_call("rank", {"scope": "site_named", "name": "대왕페이퍼"}) == []


def test_find_guard_also_covers_vague_lookups_like_info_and_status():
    from app.tools.guards import FIND_FIRST_PROBLEM, check_calls

    find = [{"tool": "find", "args": {"query": "현대석회"}}]
    for q in ["현대석회 1번 굴뚝 정보 알려줘", "대용산업 굴뚝 어때?", "현대석회 현황 보여줘"]:
        assert FIND_FIRST_PROBLEM in check_calls(find, q, ""), q


def test_situation_questions_without_a_tool_are_sent_back_to_search_law():
    """법령 단어가 없어도 '상황 + 해야 할 일·허용 여부·처분'을 묻는데 도구 없이 거절하면 search_law로 되돌린다(2026-11-27 실제 사례)."""
    from app.tools.guards import NORM_PROBLEM, check_calls

    refusal = "측정기기 고장이나 유지보수는 굴뚝 TMS 서비스 범위 밖입니다."
    for q in [
        "측정기기가 고장 나서 값이 3일째 안 들어오는데 어떻게 해야 해?",
        "경고가 계속 뜨는데 무시해도 돼?",
        "측정기기 점검한다고 며칠 꺼두면 처벌받아?",
        "자가측정 결과를 안 남기면 어떻게 돼?",
    ]:
        assert NORM_PROBLEM in check_calls([], q, refusal), q


def test_value_and_status_questions_are_not_pushed_to_search_law():
    from app.tools.guards import NORM_PROBLEM, check_calls

    text = "해당 굴뚝은 지금 값이 없습니다."
    for q in [
        "화성그린에너지밸류 1번 굴뚝 값이 3일째 안 들어오는데 왜 그래?",
        "오늘 값이 안 들어온 굴뚝은?",
        "지금 기준을 넘긴 굴뚝 알려줘",
        "다음 주 NOx 예측해줘",
        "주식 어떻게 해야 해?",  # 분야 단서가 없으면 걸지 않는다(범위 밖 거절은 그대로)
    ]:
        assert NORM_PROBLEM not in check_calls([], q, text), q
    # 도구를 불렀으면 이 검사는 하지 않는다
    assert NORM_PROBLEM not in check_calls([{"tool": "why_empty", "args": {"scope": "stack_named", "name": "대왕페이퍼"}}], "측정기기 고장 어떻게 해야 해?", "")


def test_prompt_and_tool_docs_route_situation_questions_to_search_law():
    from app.prompt import SYSTEM
    from app.tools.llm_schema import build_tools

    assert "어떻게 해야 해" in SYSTEM and "search_law" in SYSTEM
    assert "경고 원인" in SYSTEM.split("을 물으면")[0]  # '경고 원인'은 준비 중(카탈로그 대기 카드). 무시해도 되는지는 search_law
    doc = next(t["toolSpec"]["description"] for t in build_tools() if t["toolSpec"]["name"] == "search_law")
    assert "어떻게 해야 해" in doc


def test_decision_tools_are_listed_with_their_own_scopes_and_views():
    from app.tools.llm_schema import build_tools

    spec = {t["toolSpec"]["name"]: t["toolSpec"] for t in build_tools()}
    assert {"decision_status", "forecast"} <= set(spec)
    ds = spec["decision_status"]["inputSchema"]["json"]
    assert ds["properties"]["scope"]["enum"] == ["stack_named", "site_named"] and ds["required"] == ["scope"]  # 화면 선택 없음(spec 325)
    assert ds["properties"]["view"]["enum"] == ["status", "cause"]
    assert validate_call("decision_status", {"scope": "stack_named", "name": "대왕페이퍼 1번 굴뚝", "view": "cause"}) == []
    assert validate_call("decision_status", {"scope": "national"})  # 판정 상태는 굴뚝·사업장 하나
    assert validate_call("decision_status", {"scope": "stack_named", "period": "today"})  # 받지 않는 칸
    assert validate_call("forecast", {}) == [] and validate_call("forecast", {"scope": "region", "region": "경기", "top_n": 5}) == []



def test_every_tool_name_mentioned_in_docs_and_prompt_exists():
    """도구 설명·프롬프트가 가리키는 도구 이름이 실제 목록에 있다(이름을 바꾸거나 빼면 설명이 낡은 채 남지 않게, 2026-12-04)."""
    import re

    from app.prompt import SYSTEM
    from app.tools.llm_schema import build_tools

    tools = build_tools()
    names = {t["toolSpec"]["name"] for t in tools}
    words = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b|\b(?:attention|value|rank|gaps|reception|trend|margin|find|forecast)\b", SYSTEM + " ".join(t["toolSpec"]["description"] for t in tools)))
    not_tools = {"stack_named", "site_named", "stack_selected", "site_selected", "last_month", "peak_time", "top_n", "view", "known", "card", "region", "national", "favorites",
                 "exceed", "near", "latest", "today", "yesterday", "month", "status", "cause", "missing", "rate", "then", "pick", "query", "name", "pollutant", "period", "date", "measure"}
    from app.tools import catalog as C

    card_ids = set(C.load().cards)
    unknown = sorted(w for w in words if w not in names and w not in not_tools and w not in card_ids)
    assert unknown == [], f"설명·프롬프트가 없는 도구를 가리킨다: {unknown}"


def test_stage_words_point_to_decision_tools_and_measured_words_to_attention():
    from app.prompt import SYSTEM
    from app.tools.llm_schema import TOOL_DOCS

    assert "forecast" in TOOL_DOCS["attention"] and "decision_status" in TOOL_DOCS["stack_summary"] and "forecast" in TOOL_DOCS["trend"]
    assert "attention" in TOOL_DOCS["forecast"] and "search_law" in TOOL_DOCS["decision_status"]
    assert "준비 중'이라고 안내" not in SYSTEM and "13. 말 구분" in SYSTEM and "화면에서 선택한" not in SYSTEM
