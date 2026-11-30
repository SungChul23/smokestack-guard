"""③ 모델 호출 (spec 019 FR-009~FR-013, 계약 contracts/inference-endpoint.md).

활성 슬롯(추론 코드·모델 경로가 채워진 것)만 부른다. 슬롯이 없으면 "건너뜀"으로 성공한다.
응답은 해석하지 않고 슬롯별 파일로 보관한다. 판정은 ④ decide가 한다.
"""
from __future__ import annotations

import json
import os
import time

import common


def active_slots(raw: str | None = None) -> dict[str, dict]:
    """환경 변수 SLOTS(JSON) → {slot: {item, endpoint}}. 알 수 없는 슬롯 이름이면 실패."""
    slots = json.loads(raw if raw is not None else os.environ.get("SLOTS", "{}") or "{}")
    unknown = sorted(set(slots) - set(common.SLOTS))
    if unknown:
        raise ValueError(f"알 수 없는 슬롯: {unknown}")
    for name, cfg in slots.items():
        if cfg.get("item") != common.SLOTS[name] or not cfg.get("endpoint"):
            raise ValueError(f"슬롯 설정이 맞지 않다: {name} {cfg}")
    return slots


def handler(event, context=None, s3=None, runtime=None):
    t0 = time.monotonic()
    slots = active_slots()
    if not slots:
        common.log("invoke", run_id=event.get("run_id"), result="skipped_no_model", ms=round((time.monotonic() - t0) * 1000))
        return {"slots": {}, "result": "skipped_no_model"}
    # 엔드포인트 호출 경로는 US4(T028·T029)에서 채운다. 추론 코드가 없으면 슬롯이 활성화되지 않는다.
    raise NotImplementedError("슬롯 호출 경로는 아직 없다 (019 tasks T029)")
