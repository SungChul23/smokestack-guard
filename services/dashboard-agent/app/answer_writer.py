"""답 쓰기(I, 2026-12-08 B-2): 도구 결과의 요약판으로 모델이 질문에 맞게 답 글을 쓴다. 실패하면 None(호출한 쪽이 코드 문장을 그대로 쓴다).

- 켜기: AGENT_ANSWER_WRITE=1(기본 꺼짐 — 실제 Haiku로 답 글을 확인하고 켠다). 모델: ANSWER_MODEL_ID(없으면 에이전트 모델).
- 모델이 받는 것: [질문] + [사실](결과마다 요약판: 기준·핵심 값·위 3행·표 안내). 표 전체·안내 문구·기준 시각은 받지 않는다 —
  표는 화면이 그리고, 안내 문구·기준 시각은 코드가 답 끝에 그대로 붙인다.
- 검사(통과 못 하면 코드 문장): 숫자가 [사실]·질문에 있는지(법령 요약과 같은 검사), 마크다운 표·제목을 쓰지 않았는지, 빈 글이 아닌지.
  다시 쓰게 하지 않는다(12-06 결정: 틀림은 Bedrock을 다시 부르지 않고 단답).
- 쓰지 않는 경우: 법령만 묻은 답(법령 요약이 이미 답이다)·폼·후보 고르기·용어 설명만 있는 답.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from app.answer_prompt import SYSTEM
from app.docs_search import unsupported_numbers
from app.facts import brief

MAX_TOKENS = 500
_TABLE_OR_HEADING = re.compile(r"^\s*(?:\|.*\||#{1,6}\s)", re.M)  # 마크다운 표 줄·제목(표는 화면이 그린다, 12-08)
_SKIP_ONLY = {"search_law", "explain"}  # 이것만 있는 답은 이미 정해진 글이 답이다


def enabled() -> bool:
    return os.environ.get("AGENT_ANSWER_WRITE", "0") == "1"


def model_for(default: str) -> str:
    return os.environ.get("ANSWER_MODEL_ID") or default


def wants(results: list[Any]) -> bool:
    """이 결과들에 답 쓰기를 쓰나: 정상·빈 결과가 하나 이상이고, 법령·용어 설명만 있는 답이 아니다."""
    rs = [r if isinstance(r, dict) else r.to_dict() for r in results]
    ok = [r for r in rs if r.get("status") in ("ok", "empty")]
    return bool(ok) and not all(r.get("tool") in _SKIP_ONLY for r in ok)


def facts_block(results: list[Any]) -> str:
    """결과마다 요약판. 표 번호는 화면이 표를 그리는 순서(행이 있는 결과 순)와 같게."""
    blocks, n = [], 0
    for r in results:
        d = r if isinstance(r, dict) else r.to_dict()
        has_table = bool(d.get("columns")) and bool(d.get("rows"))
        n += 1 if has_table else 0
        blocks.append(brief(d, n if has_table else None))
    return "\n\n".join(blocks)


def check(text: str, context: str) -> str | None:
    """문제 한 줄(없으면 None)."""
    if not text.strip():
        return "빈 글"
    if _TABLE_OR_HEADING.search(text):
        return "마크다운 표·제목을 씀"
    bad = unsupported_numbers(text, context)
    if bad:
        return "사실에 없는 숫자 " + ", ".join(bad[:5])
    return None


def write(bedrock: Any, model_id: str, question: str, results: list[Any]) -> dict[str, Any]:
    """→ {"text": 답 글 또는 None, "problem", "tokens_in", "tokens_cache", "tokens_out", "ms", "model"}."""
    t0 = time.perf_counter()
    facts = facts_block(results)
    user = f"[질문]\n{question}\n\n[사실]\n{facts}"
    resp = bedrock.converse(modelId=model_id, system=[{"text": SYSTEM}, {"cachePoint": {"type": "default"}}],
                            messages=[{"role": "user", "content": [{"text": user}]}], inferenceConfig={"maxTokens": MAX_TOKENS, "temperature": 0.0})
    text = "".join(c.get("text", "") for c in resp["output"]["message"]["content"]).strip()
    usage = resp.get("usage", {})
    problem = check(text, f"{question}\n{facts}")
    return {"text": None if problem else text, "problem": problem, "raw": text, "model": model_id, "ms": int((time.perf_counter() - t0) * 1000),
            "tokens_in": int(usage.get("inputTokens", 0)), "tokens_cache": int(usage.get("cacheReadInputTokens", 0)), "tokens_out": int(usage.get("outputTokens", 0))}
