"""모델의 도구 호출을 실행하기 전에 코드가 하는 검사. 문제가 있으면 문장으로 돌려주고, 루프가 모델에게 1회 다시 시킨다.

검사하는 것(모델 판단이 아니라 규칙으로 확정되는 것만)
- 스키마 위반: 없는 도구·받지 않는 칸·허용 값이 아닌 값·필수 칸 누락
- 불필요한 폼: 기본값이 있는 칸(또는 기본 범위가 전국인 카드의 지역·이름 칸)을 사용자에게 묻겠다는 request_form
기본값으로 조용히 실행하지 않는 이유: 모델이 형식 요청으로 돌린 질문의 뜻(예: '이번 달')이 기본값(예: 오늘)과 다를 수 있다.
"""

from __future__ import annotations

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


# 12-08: 도구 없이 글로 답한 차례를 질문 낱말·글 모양으로 가리던 정규식 5개(LAW_QUESTION·NORM_QUESTION·NORM_DOMAIN·ASKS_IN_TEXT·NO_TOOL_DATA)를 지웠다.
# 모델 글은 사용자에게 보이지 않고, 도구 없는 글 답은 chat이 고정 문장(cannot unclear)으로 바꾼다. 분야 Agent는 도구를 꼭 고른다.


def check_calls(calls: list[dict[str, Any]], question: str = "", text: str = "") -> list[str]:
    """호출 목록의 문제(빈 목록이면 통과). 각 문제는 모델에게 그대로 보여 줄 수 있는 한 문장."""
    problems: list[str] = []
    for c in calls:
        tool, args = c["tool"], c.get("args") or {}
        problems += [f"{tool}: {p}" for p in validate_call(tool, args)]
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
