"""카드 요청(/agent/card) 실행: 카탈로그 검사 → 엔진별 실행.

엔진은 카탈로그의 card.engine이 정한다.
- db: SQL 조회(plan_call.run_tool). 모델 호출 없음.
- law_fixed: 원문을 읽고 정리해 둔 고정 답(law_fixed). 모델·검색 호출 없음.
- law_search: 문서 검색 + 모델 요약(chat._search_law). 카드 가운데 유일하게 모델을 부른다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.tools import catalog as cat_
from app.tools.core import ToolResult
from app.tools.plan_call import Ctx, PlanError, run_tool


def run_card(plan: dict[str, Any], *, ctx: Callable[[], Ctx], docs: Any = None, guardrail: Callable[[], Any] | None = None) -> tuple[ToolResult, cat_.Prepared]:
    """ctx·guardrail은 만드는 함수로 받아 필요한 카드에서만 만든다(법령 카드는 DB를, DB 카드는 가드레일을 쓰지 않는다)."""
    p = cat_.prepare(plan)
    if p.status != "ok":
        return ToolResult(p.card, p.status, notices=p.notices), p
    if p.engine in ("law_fixed", "law_search"):
        from app.chat import (
            run_law_card,  # chat은 Bedrock·가드레일을 읽으므로 법령 카드일 때만 불러온다
        )

        return run_law_card(p.tool, p.args, docs, guardrail() if guardrail and p.engine == "law_search" else None), p
    try:
        return run_tool(p.tool, p.args, ctx()), p
    except PlanError as e:
        return ToolResult(p.card, "error", notices=[str(e)]), p
