"""자유 입력 오케스트레이션(spec 326, 1단계 위임형).

고정 계획(코드) → Supervisor(코드 먼저, 모르면 짧은 분류 호출) → 분야 Agent(데이터·판정·법령, 안전망은 일반)를 LangGraph StateGraph로 잇는다.
Agent는 도구만 고르고, 고른 호출은 기존 도구 이름·칸으로 풀어 chat._ask의 검사·실행·답 작성·저장에 그대로 넘긴다.
기본으로 쓴다. AGENT_ORCH=0이면 지금의 단일 경로(도구 17개 + 규칙 13개)로 되돌린다(FR-022). 모델에게 보이는 글은 contracts/agent-prompts.md.
"""

import os


def open_mode() -> bool:
    """진단 시험 전용(12-05, AGENT_OPEN=1): 분야 나누기·코드 보정·맥락 자르기를 끄고 일반 Agent(도구 전체)에게 그대로 맡긴다. 운영에서는 켜지 않는다."""
    return os.environ.get("AGENT_OPEN") == "1"


def split_mode() -> bool:
    """분야를 나누는가. 기본은 나눈다(Supervisor + 데이터·판정·법령 Agent).
    AGENT_SPLIT=0이면 하나짜리 Agent(Supervisor 없이 Agent 하나가 데이터·판정·법령 도구를 본다).
    12-06 고정 31문항에서 둘의 차이는 1~2문항(측정 흔들림 안쪽)이라 구조는 아직 정하지 않았다."""
    return os.environ.get("AGENT_SPLIT", "1") != "0"


def enabled() -> bool:
    return os.environ.get("AGENT_ORCH", "1") != "0"
