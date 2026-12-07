"""카드 요청(/agent/card) 실행: 카탈로그 검사 → 엔진별 실행.

엔진은 카탈로그의 card.engine이 정한다.
- db: SQL 조회(plan_call.run_tool). 모델 호출 없음.
- law_fixed: 원문을 읽고 정리해 둔 고정 답(law_fixed). 모델·검색 호출 없음.
- law_search: 문서 검색 + 모델 요약(chat._search_law). 카드 가운데 유일하게 모델을 부른다.

질문(모델 도구)에서 나온 후보를 고른 계획(via=ask)은 카탈로그 검사 없이 그 모델 도구로 실행한다(_run_asked, 12-07).
결과가 정상이면 follow_up이 꼬리물기 카드 1장을 고른다(catalog.pick_next, cards.json의 next). 모델 호출 없음.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from app.tools import catalog as cat_
from app.tools.core import ToolResult
from app.tools.plan_call import TOOLS, Ctx, PlanError, _site_name, run_tool


def run_card(plan: dict[str, Any], *, ctx: Callable[[], Ctx], docs: Any = None, guardrail: Callable[[], Any] | None = None) -> tuple[ToolResult, cat_.Prepared]:
    """ctx·guardrail은 만드는 함수로 받아 필요한 카드에서만 만든다(법령 카드는 DB를, DB 카드는 가드레일을 쓰지 않는다)."""
    if plan.get("via") == "ask":
        return _run_asked(plan, ctx)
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


def _run_asked(plan: dict[str, Any], ctx: Callable[[], Ctx]) -> tuple[ToolResult, cat_.Prepared]:
    """질문에서 나온 후보를 고른 실행(chat._pick_plan이 via=ask를 단다). 카드 목록이 아니라 그 질문이 부른 모델 도구를 같은 검사로 실행한다:
    카드는 모델 도구보다 받는 칸·값이 좁아 고르면 막혔다(12-07 운영: 포스코 굴뚝). 화면이 넣은 대상(target·target_b)은 도구 형식 검사 밖의 칸이다."""
    from app.tools.llm_schema import validate_call

    tool = str(plan.get("card") or "")
    args = dict(plan["args"]) if isinstance(plan.get("args"), dict) else {}
    if args.pop("ask_scope", None):  # 전국/즐겨찾기를 물은 고르기(chat SCOPE_ASK, 12-07): 화면이 target에 넣은 값을 범위로
        pick = str(args.pop("target", "") or "")
        args["scope"] = pick if pick in ("national", "favorites") else "national"
    p = cat_.Prepared(tool, "db", tool, args, card_args=args, key=cat_.plan_key(tool, args))
    if tool not in TOOLS:
        return ToolResult(tool, "error", notices=[f"모르는 도구입니다: {tool or '-'}"]), replace(p, status="error")
    problems = validate_call(tool, {k: v for k, v in args.items() if k not in ("target", "target_b")})
    if problems:
        return ToolResult(tool, "error", notices=["이 요청은 실행할 수 없습니다: " + "; ".join(problems[:3])]), replace(p, status="error")
    try:
        return run_tool(tool, args, ctx()), p
    except PlanError as e:
        return ToolResult(tool, "error", notices=[str(e)]), p


NO_NEXT = frozenset({"error", "needs_input", "unsupported"})


def follow_up(result: ToolResult, prep: cat_.Prepared, seen: set[str] | frozenset[str], db: Any | None) -> dict | None:
    """꼬리물기 카드 1장(없으면 None). 오류·대상 고르기·준비 안 된 카드에는 주지 않는다.
    결과 행의 굴뚝은 stack_key(또는 site_id + 굴뚝 번호)로 '사업장id:굴뚝번호'를 찾는다(DB가 있을 때만)."""
    if prep.status != "ok" or result.status in NO_NEXT:
        return None

    def row_target(row: dict) -> str | None:
        key = row.get("stack_key")
        if db is None or not key:
            return None
        from app.tools.core import target_of

        return target_of(db, key)  # 겹치는 번호도 화면과 같은 id('15-2')

    def same_subject(args: dict) -> str:
        t = str(args.get("target") or "")
        if t and db is not None:
            sid, _, code = t.partition(":")
            name = _site_name(db, sid)
            if name:
                return f"{name} 굴뚝 {code}" if code else name
        return str(args.get("name") or "")

    # summary._status: 결과 상태(비었는지)도 규칙 조건으로 쓸 수 있게 한다(12-04 점검: 빈 결과는 다음 카드가 없어 막다른 길)
    return cat_.pick_next(prep, list(result.rows or []), {**dict(result.summary or {}), "_status": result.status}, seen, row_target=row_target, same_subject=same_subject)
