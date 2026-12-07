"""로컬 전용: Bedrock 모델 호출을 사람(또는 Claude Code)이 대신 답하는 파일 다리로 바꾼다.

AGENT_LOCAL_BRIDGE_DIR 이 있을 때만 쓰인다(로컬 개발용. 서버·AWS에는 설정하지 않는다).
요청을 `<dir>/req_<번호>.json`으로 쓰고, `<dir>/res_<번호>.json`이 생길 때까지 기다린다.
응답 파일은 Bedrock Converse 응답과 같은 모양이다:
  {"output": {"message": {"role": "assistant", "content": [{"text": "..."} 또는 {"toolUse": {"toolUseId": "t1", "name": "...", "input": {...}}}]}},
   "stopReason": "end_turn" | "tool_use", "usage": {"inputTokens": 0, "outputTokens": 0}}
모델 호출 비용이 없다. 다만 답하는 쪽이 실제 모델이 아니므로 도구 선택 정확도를 재는 용도로는 쓰지 않는다(흐름·화면 확인용).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

WAIT_SECONDS = float(os.environ.get("AGENT_LOCAL_BRIDGE_WAIT", "900"))


class BridgeClient:
    """boto3 bedrock-runtime 클라이언트처럼 converse()만 흉내 낸다."""

    def __init__(self, directory: str | Path, wait: float = WAIT_SECONDS, poll: float = 0.5) -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.wait, self.poll = wait, poll
        self._lock = threading.Lock()  # 여러 스레드(평가 --workers)가 같은 번호를 잡아 같은 임시 파일에 겹쳐 쓰지 않게(2026-12-03 'Extra data' 깨짐)

    def _next_id(self) -> int:
        nums = [int(p.stem.split("_")[1]) for p in self.dir.glob("req_*.json") if p.stem.split("_")[1].isdigit()]
        return max(nums, default=0) + 1

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            n = self._next_id()
            req, res = self.dir / f"req_{n:04d}.json", self.dir / f"res_{n:04d}.json"
            tmp = req.with_suffix(".tmp")
            tmp.write_text(json.dumps(kwargs, ensure_ascii=False, default=str), encoding="utf-8")
            tmp.replace(req)  # 다 쓴 뒤에 나타나게 한다
        deadline = time.monotonic() + self.wait
        while time.monotonic() < deadline:
            if res.exists():
                try:
                    return json.loads(res.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass  # 쓰는 중이면 다시 읽는다
            time.sleep(self.poll)
        raise TimeoutError(f"로컬 다리 응답이 없습니다: {res.name}")


def bridge_from_env() -> BridgeClient | None:
    d = os.environ.get("AGENT_LOCAL_BRIDGE_DIR")
    return BridgeClient(d) if d else None
