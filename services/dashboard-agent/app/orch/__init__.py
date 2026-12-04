"""자유 입력 오케스트레이션(spec 326, 1단계 위임형).

고정 계획(코드) → Supervisor(코드 먼저, 모르면 짧은 분류 호출) → 분야 Agent(데이터·판정·법령, 안전망은 일반)를 LangGraph StateGraph로 잇는다.
Agent는 도구만 고르고, 고른 호출은 기존 도구 이름·칸으로 풀어 chat._ask의 검사·실행·답 작성·저장에 그대로 넘긴다.
기본으로 쓴다. AGENT_ORCH=0이면 지금의 단일 경로(도구 17개 + 규칙 13개)로 되돌린다(FR-022). 모델에게 보이는 글은 contracts/agent-prompts.md.
"""

import os


def enabled() -> bool:
    return os.environ.get("AGENT_ORCH", "1") != "0"
