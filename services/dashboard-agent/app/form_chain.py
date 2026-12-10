"""폼 체이닝(12-10): 여러 가지를 한 번에 물었는데 빠진 요소가 있어 폼·후보를 냈을 때, 채우면 처음 질문의 남은 부분까지 이어서 답한다.

- 폼을 낸 답에 '기다리는 질문'(waiting)을 남긴다: 처음 질문, 이미 답한 글. 운영은 대화 기록의 답 근거(evidence.waiting), 로컬(저장 꺼짐)은 서버 메모리.
- 화면은 채운 폼·고른 후보를 지금처럼 /agent/card로 보낸다(source=model·pick). main.run_card가 그 결과를 들고 반복형 에이전트를 이어 돌린다.
- 이름 칸은 자유 입력이다. 굴뚝 이름도 사업장 이름도 받고(fill_plan), 못 찾으면 같은 폼을 다시 낸다.
- 채운 이름이 여러 곳이라 후보를 다시 고르게 하면 기다리는 질문을 그대로 넘긴다. 사용자가 다른 것을 물으면 기다리던 질문은 버린다.
- 반복형 에이전트(AGENT_LOOP=1)에서만 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.guard import mask_pii

SOURCES = ("model", "pick")  # 에이전트가 낸 폼을 채운 것, 후보를 고른 것
SAID_MAX = 1500
LOCAL_MAX = 100  # 메모리에 둘 사용자 수
_local: dict[str, dict[str, Any]] = {}


@dataclass
class Filled:
    """사용자가 채운 폼의 결과."""

    result: Any  # ToolResult
    name: str  # 채운 대상의 이름(없으면 빈 글)
    said: str  # 처음 질문에서 이미 답한 글
    plan: dict[str, Any]  # 실행한 계획 {tool, args}


def waiting(question: str, out: dict[str, Any], before: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """이 답이 폼·후보로 끝났으면 기다리는 질문, 아니면 None. before: 앞서 기다리던 것(답한 글을 잇는다). turns: 처음 질문부터 이 답까지의 턴 수."""
    ask = out.get("form") or out.get("pick")
    if not ask:
        return None
    b = before or {}
    said = "\n".join(x for x in (b.get("said"), out.get("answered")) if x)
    item = ((out.get("form") or {}).get("args") or {}).get("pollutant") or b.get("item")
    return {**({"item": item} if item else {}), "q": mask_pii(question)[:500], "said": mask_pii(said)[-SAID_MAX:], "turns": int(b.get("turns") or 0) + 1}


def fill_plan(plan: dict[str, Any], w: dict[str, Any] | None) -> dict[str, Any]:
    """대상을 묻는 폼(값 카드)을 채운 계획 → 그 대상의 지금 상태. 값 카드는 굴뚝 하나·물질 하나만 받아 '특정 사업장의 전체 굴뚝'을 채울 수 없었다(12-10).
    기다리는 질문이 없거나 다른 카드면 그대로."""
    from app.loop_tools import inner_calls

    args = plan.get("args") if isinstance(plan.get("args"), dict) else {}
    name, target = str(args.get("name") or "").strip(), str(args.get("target") or "")
    if not w or plan.get("via") == "ask" or plan.get("card") != "value" or not (name or target):
        return plan
    [(tool, out)] = inner_calls("data_status", {"target": name or target, "item": w.get("item")})
    if target:  # 고른 후보(식별자)가 이름보다 먼저다
        out = {**{k: v for k, v in out.items() if k != "name"}, "scope": "stack_named" if ":" in target else "site_named", "target": target}
    return {"card": tool, "args": out, "via": "ask"}


def keep_local(sub: str | None, w: dict[str, Any] | None, history: list[dict] | None = None) -> None:
    key = sub or ""
    _local.pop(key, None)
    if w:
        _local[key] = {**w, "history": history or []}
        while len(_local) > LOCAL_MAX:
            _local.pop(next(iter(_local)))


def take_local(sub: str | None) -> dict[str, Any] | None:
    return _local.pop(sub or "", None)
