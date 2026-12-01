"""AWS Bedrock 가드레일(2차) 연결 + 가드 기록 한 줄. A의 연결 계약(spec 017, agent-guard-connection.md)을 따른다.

- 설정(가드레일 ID·버전·차단 목록)은 코드에 적지 않고 SSM에서 읽는다(`guard_result.load_config`). 5분 캐시.
- 켜는 법: 기본은 자동(SSM 설정을 읽을 수 있으면 켬). GUARDRAIL_ENABLED=0으로 끄고 =1로 강제한다. 못 읽으면 '건너뜀'이다 — 1차 가드(guard.py)는 항상 돈다.
- 호출이 실패하면 읽기 답은 계속한다(계약 "꼭 지킬 것" 3). 실패는 기록(ERROR)으로 남긴다.
- guard_result.py는 A의 services/agent-guard/guard_result.py를 고치지 않고 복사한 것이다.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from app import guard_result as gr
from app.activity_log import log

_CACHE_SECONDS = 300


def guard_log(layer: str, direction: str, action: str, reason: str, tool: str | None, sub: str | None, text: str, version: str | None = None, ms: float = 0) -> None:
    """Dashboards '에이전트 가드'용 기록 한 줄. question에는 가린 문장만 넣는다(원문 금지)."""
    log.info(json.dumps({
        "log_type": "activity", "event": "agent_guard", "layer": layer, "direction": direction, "action": action,
        "reason": reason, "tool": tool or "none", "sub": sub, "guardrail_version": version if layer == "guardrail" else None,
        "question": text[:300], "ms": ms,
    }, ensure_ascii=False))


class Guardrail:
    """ApplyGuardrail 호출 묶음. br(bedrock-runtime)·ssm 클라이언트는 밖에서 받는다(시험에서 가짜를 넣는다)."""

    def __init__(self, br: Any, ssm: Any, br_grounded: Any = None) -> None:
        # br: 계약의 시간 제한(연결 2초·읽기 3초). br_grounded: 근거 확인용(조각 수천 자를 같이 보내 3초를 넘는다: 실측 3.0~3.3초)
        self.br, self.ssm, self.br_grounded = br, ssm, br_grounded
        self._cfg: gr.Config | None = None
        self._at = 0.0

    def config(self) -> gr.Config:
        if self._cfg is None or time.monotonic() - self._at > _CACHE_SECONDS:
            self._cfg, self._at = gr.load_config(self.ssm), time.monotonic()
        return self._cfg

    def check(self, source: str, text: str, grounding: str | None = None, query: str | None = None) -> gr.Result:
        client = self.br_grounded if (grounding and self.br_grounded is not None) else self.br
        return gr.check(client, self.config(), source, text, grounding=grounding, query=query)

    @property
    def version(self) -> str | None:
        return self._cfg.version if self._cfg else None


_state: dict[str, Any] = {"g": None, "retry_at": 0.0}
_RETRY_SECONDS = 300


def _make() -> Guardrail:
    import boto3
    from botocore.config import Config

    g = Guardrail(
        boto3.client("bedrock-runtime", region_name=gr.REGION, config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1})),
        boto3.client("ssm", region_name=gr.REGION, config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1})),
        boto3.client("bedrock-runtime", region_name=gr.REGION, config=Config(connect_timeout=2, read_timeout=12, retries={"max_attempts": 1})),
    )
    g.config()  # SSM 설정을 읽을 수 있는지 먼저 본다(없으면 예외 → 꺼짐)
    return g


def get_guardrail() -> Guardrail | None:
    """가드레일(2차)을 쓸 수 있으면 돌려주고, 아니면 None(1차 guard.py만).

    GUARDRAIL_ENABLED: 0 = 끔 · 1 = 켬(설정을 못 읽으면 오류가 호출마다 기록된다) · 없음 = 자동(기본).
    자동: SSM `/tms/app/config/guardrail-*`를 읽을 수 있으면 켠다 — 운영 서버(역할에 권한 있음)는 설정 없이 켜지고,
    권한이 없는 PC(로컬 개발)는 꺼진 채 계속한다. 못 읽었으면 5분 뒤에 다시 시도한다.
    """
    mode = os.environ.get("GUARDRAIL_ENABLED", "auto")
    if mode == "0":
        return None
    if _state["g"] is not None:
        return _state["g"]
    if mode != "1" and time.monotonic() < _state["retry_at"]:
        return None
    try:
        _state["g"] = _make()
    except Exception as e:  # noqa: BLE001 권한 없음·자격 없음·네트워크
        log.warning("guardrail off (%s)", type(e).__name__)
        _state["retry_at"] = time.monotonic() + _RETRY_SECONDS
        return None
    return _state["g"]
