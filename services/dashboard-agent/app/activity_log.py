"""활동 기록(한 줄 JSON → 서버 표준 출력 → CloudWatch `/tms/app/agent` → A의 라우터 → OpenSearch `activity-*` → Dashboards).

- `log_type: "activity"`인 줄은 A의 로그 라우터(014)가 자동으로 activity 인덱스로 보낸다(새 이벤트를 추가해도 라우터는 그대로).
- 이벤트: `agent_guard`(가드에 걸리거나 실패한 것, spec 017) · `agent_ask`(질문 한 건의 입력·모델이 한 일·답, `app/chat.py`).
- 질문·답은 개인정보를 가린 문장만 남기고 길이를 자른다(원문·결과 표 행은 남기지 않는다).
- 로거 설정이 없으면 INFO가 버려져 기록이 비므로, 여기서 표준 출력 핸들러를 건다(`_StdoutHandler`는 쓸 때마다 현재 sys.stdout을 쓴다).
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger("agent")


class _StdoutHandler(logging.StreamHandler):
    """쓸 때마다 현재 sys.stdout을 쓰는 핸들러(시험이 출력을 바꿔치기해도 따라간다)."""

    @property
    def stream(self):  # type: ignore[override]
        return sys.stdout

    @stream.setter
    def stream(self, _value) -> None:
        pass


def _ensure_log_output() -> None:
    if not log.handlers:
        handler = _StdoutHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
    if log.level == logging.NOTSET:
        log.setLevel(logging.INFO)


_ensure_log_output()


def emit(event: str, **fields: Any) -> None:
    """활동 기록 한 줄. ts는 서울 시각(CloudWatch 도착 시각과 별도로 서버가 처리한 시각)."""
    rec = {"log_type": "activity", "event": event, "ts": datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds"), **fields}
    log.info(json.dumps(rec, ensure_ascii=False, default=str))
