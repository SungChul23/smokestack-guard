"""답 쓰기 system(app/answer_prompt.py, 12-08 B-3): 배경 지식의 숫자가 코드 상수와 같고, 12-05·12-08 결정이 들어 있는지."""

from __future__ import annotations

from app.answer_prompt import BACKGROUND, SYSTEM, WRITING
from app.tools.core import LAG_NOTICE_HOURS, LATEST_LABEL


def test_background_numbers_come_from_code_constants():
    assert "주의 70~80%, 경고 80~90%, 위험 90~100%, 초과 100% 이상" in BACKGROUND
    assert f"'지금' = {LATEST_LABEL}" in BACKGROUND and f"{LAG_NOTICE_HOURS}시간 넘게 늦으면" in BACKGROUND
    assert "'위험한 곳'은 위험 이상(위험·초과)" in BACKGROUND  # 12-08 결정 C-4


def test_writing_rules_hold_the_decisions():
    assert "[사실]에 있는 것만" in WRITING and "시스템이 답 끝에 그대로 붙인다" in WRITING  # 안내·기준 시각은 코드가 붙인다
    assert "표는 그리지 않는다" in WRITING and "표(|)" in WRITING  # 12-08: 표는 도구가, 화면이 그린다
    assert "서두" in WRITING  # 12-05: 서두 요약 금지
    assert SYSTEM.startswith(BACKGROUND) and len(SYSTEM) < 3000  # 캐시되는 앞부분, 짧게
