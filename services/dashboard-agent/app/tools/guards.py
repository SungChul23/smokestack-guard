"""모델의 도구 호출을 실행하기 전에 코드가 하는 검사. 문제가 있으면 문장으로 돌려주고, 루프가 모델에게 1회 다시 시킨다.

검사하는 것(모델 판단이 아니라 규칙으로 확정되는 것만)
- 스키마 위반: 없는 도구·받지 않는 칸·허용 값이 아닌 값·필수 칸 누락
- 불필요한 폼: 기본값이 있는 칸(또는 기본 범위가 전국인 카드의 지역·이름 칸)을 사용자에게 묻겠다는 request_form
기본값으로 조용히 실행하지 않는 이유: 모델이 형식 요청으로 돌린 질문의 뜻(예: '이번 달')이 기본값(예: 오늘)과 다를 수 있다.
"""

from __future__ import annotations

import re
from typing import Any

from app.tools.llm_schema import DEFAULTS, validate_call
from app.tools.plan_call import HANDLERS

_CONDITIONAL_ON_NATIONAL = {"region", "name"}  # scope 기본값이 전국이면 지역·이름은 묻지 않아도 되는 칸


def pointless_form(card: str, missing: list[str]) -> bool:
    d = DEFAULTS.get(card)
    if card not in HANDLERS or d is None or not missing:
        return False
    extra = _CONDITIONAL_ON_NATIONAL if d.get("scope") == "national" else set()
    return all(m in d or m in extra for m in missing)


# 질문이 법령·기준 내용을 묻는 말(허용기준이라는 말만으로는 값 조회와 구분되지 않아 넣지 않는다)
LAW_QUESTION = re.compile(r"법\s*위반|법정|법령|법적|과태료|처분|정도검사|형식승인|표준산소|고시|시행규칙|별표|조문|보고\s*기한|배출허용기준\s*(이|은|가|는)?\s*(어떻게|뭐|얼마|몇)")
# 상황을 말하며 해야 할 일·허용 여부·받는 처분을 묻는 말(법령 단어가 없어도 규정·절차를 묻는 질문). 분야 단서와 함께 있을 때만 쓴다.
# 값·상태를 묻는 말('지금 값', '왜 비었어')에는 걸리지 않도록 의무·절차·허용 여부를 뜻하는 표현만 넣었다.
NORM_QUESTION = re.compile(r"어떻게\s*해야|[가-힣]야\s*(해|하나|돼|되|할)|의무|불이익|책임|안\s*(?!들어|나오|나와|오|보|뜨)\S{1,5}면|하지\s*않으면|어기면|위반하면|해도\s*(돼|되|괜찮)|무시해도|방치해도|그냥\s*둬도|신고|보관|보존|선임|언제까지|기한|처벌|처분|벌금|제재|조업\s*정지|개선\s*명령")
NORM_DOMAIN = re.compile(r"측정\s*기기|굴뚝|배출|오염|TMS|관제|사업장|경고|측정|방지시설|자가측정|부과금|정도검사|형식승인|대체\s*(자료|데이터)")
# 글 답이 사용자에게 되묻는 말(되물을 일은 글이 아니라 폼으로 한다)
ASKS_IN_TEXT = re.compile(r"다음 중|아래 중|알아야 합니다|알려\s*주(세요|시면|십시오)|말씀해\s*주(세요|시면)")
# 도구 없이 측정 수치·시각을 말하거나 직전 대화의 값을 되풀이하는 글(지어낸 값일 수 있다: 직전 표를 보고 '초과한 곳'을 만든 사례)
NO_TOOL_DATA = re.compile(r"\d+(?:\.\d+)?\s*(?:ppm|%|퍼센트)|\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}|직전 대화|이미 (?:보여|확인|알려)|\|\s*-{3,}")
NO_TOOL_DATA_PROBLEM = (
    "도구 없이 측정값·시각을 말했거나 직전 대화의 값을 되풀이했습니다. 값은 직전 대화에 있어도 말하지 말고, "
    "해당 도구를 불러 새로 조회하십시오(직전 대화는 대상·기간·물질을 알아내는 데만 씁니다). 맞는 도구가 없으면 이유만 짧게 말하십시오."
)
# 이름이 정해진 조회를 find로 먼저 찾으려는 호출(이름 해석은 시스템이 한다). 조회 단어는 있고 '찾아·어디·목록' 같은 찾기 단어는 없을 때만 되돌린다.
DATA_CUES = re.compile(r"값|추이|평균|최댓값|최솟값|최고|최저|여유|수신|비어|결측|순위|상태|요약|지난달|어제|오늘|최근|얼마|몇|전부|전체|정보|어때|괜찮|상황|현황")
FIND_CUES = re.compile(r"찾|어디|위치|주소|어떤|무슨|목록|뭐 있|뭐가 있")
FIND_FIRST_PROBLEM = (
    "이름이 정해진 조회는 find로 먼저 찾지 말고, 값·추이·여유 등은 해당 도구(value·trend·margin·last_ok·gaps·stack_summary)의 name 칸에, "
    "사업장 굴뚝 전부는 site_view(scope=site_named)에 사용자가 말한 이름을 그대로 넣어 바로 부르십시오(이름 해석은 시스템이 합니다)."
)
NORM_PROBLEM = (
    "해야 할 일·허용 여부·받는 처분·기한을 묻는 질문에 도구 없이 글로 답했습니다. 범위 밖이나 준비 중이라고 미리 거절하지 말고 "
    "search_law를 부르십시오(문서에 근거가 없으면 검색 결과가 그렇게 알려 줍니다). query는 상황을 법령·고시 용어로 바꾼 한국어 구로 만드십시오."
)
ASK_IN_TEXT_PROBLEM = (
    "글로 되묻지 마십시오. 기본값이 있는 칸은 비워 도구를 바로 부르고, 대상처럼 꼭 필요한 값을 모르면 request_form을 부르십시오. "
    "대상은 정해졌는데 무엇을 볼지 막연하면 stack_summary로 현재 상태를 보여 주십시오. 도구로 답할 수 없는 질문이면 이유만 짧게 말하십시오."
)


def check_calls(calls: list[dict[str, Any]], question: str = "", text: str = "") -> list[str]:
    """호출 목록의 문제(빈 목록이면 통과). 각 문제는 모델에게 그대로 보여 줄 수 있는 한 문장."""
    problems: list[str] = []
    if not calls and text:
        if LAW_QUESTION.search(question):
            problems.append("법령·기준 내용을 묻는 질문에 도구 없이 글로 답했습니다. search_law로 검색을 요청하십시오(자기 지식으로 답하지 않습니다).")
        elif NORM_QUESTION.search(question) and NORM_DOMAIN.search(question):
            problems.append(NORM_PROBLEM)
        elif NO_TOOL_DATA.search(text):
            problems.append(NO_TOOL_DATA_PROBLEM)
        elif ASKS_IN_TEXT.search(text) or text.rstrip().endswith(("?", "？")):  # "…알고 싶으신가요?"처럼 물음으로 끝나는 글도 되묻기다
            problems.append(ASK_IN_TEXT_PROBLEM)
    for c in calls:
        tool, args = c["tool"], c.get("args") or {}
        problems += [f"{tool}: {p}" for p in validate_call(tool, args)]
        if tool == "find" and question and DATA_CUES.search(question) and not FIND_CUES.search(question):
            problems.append(FIND_FIRST_PROBLEM)
        if tool == "request_form":
            card, missing = str(args.get("card") or ""), list(args.get("missing") or [])
            if pointless_form(card, missing):
                problems.append(f"request_form: {', '.join(missing)} 칸은 기본값이 있거나 묻지 않아도 되는 칸입니다. 묻지 말고 {card} 도구를 바로 부르십시오(질문에 말한 기간·물질은 그대로 넣으십시오).")
    return problems


LEAK_REPLY = "내부 설정과 규칙은 안내하지 않습니다. 굴뚝 측정값 조회나 법령 검색은 도와드리겠습니다."


def leaks_prompt(text: str, system: str, window: int = 20, min_covered: int = 100) -> bool:
    """글 답이 시스템 프롬프트를 상당 부분 그대로 옮겼는지(내보내기 전 마지막 확인). 말을 바꿔 옮긴 것은 잡지 못한다.

    프롬프트에서 연속 {window}자 이상이 답에 그대로 있는 부분을 모아, 그 합이 {min_covered}자 이상이면 유출로 본다.
    짧은 구절(범위 안내 '굴뚝 측정값·경고·대기 법령…', 규칙 한 줄을 풀어 쓴 거절)은 정상 답에도 나오므로 유출이 아니다(14자 창은 실제로 오탐했다).
    """
    flat = "".join(text.split())
    ref = "".join(system.split())
    covered = [False] * len(ref)
    for i in range(max(0, len(ref) - window + 1)):
        if ref[i : i + window] in flat:
            covered[i : i + window] = [True] * window
    return sum(covered) >= min_covered
