"""① 새 데이터 확인 (spec 019 FR-002, research R2).

수집기 상태 파일의 last_changed_at(원문이 바뀌어 저장된 마지막 시각)이
추론 상태 파일의 source_changed_at보다 새로우면 진행한다. 파일 두 개만 읽는다(VPC·pandas 없음).
"""
from __future__ import annotations

from datetime import datetime

import common


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def decide_new(collector: dict | None, state: dict | None, force: bool = False) -> tuple[bool, str | None]:
    if not collector or not collector.get("last_changed_at"):
        raise RuntimeError("수집기 상태 파일이 없거나 last_changed_at이 없다 (수집 중단 확인 필요)")
    src = collector["last_changed_at"]
    prev = (state or {}).get("source_changed_at")
    has_new = force or prev is None or _ts(src) > _ts(prev)
    return has_new, src


def handler(event, context=None, s3=None):
    import time

    t0 = time.monotonic()
    if s3 is None:
        import boto3

        s3 = boto3.client("s3")
    force = bool((event or {}).get("force", False))
    collector = common.get_json(s3, common.RAW_BUCKET, common.COLLECTOR_STATE_KEY)
    state = common.get_json(s3, common.RESULTS_BUCKET, common.INFERENCE_STATE_KEY)
    has_new, src = decide_new(collector, state, force)
    common.log(
        "precheck", has_new=has_new, force=force, source_changed_at=src,
        last_processed=(state or {}).get("source_changed_at"), ms=round((time.monotonic() - t0) * 1000),
    )
    return {"has_new": has_new, "source_changed_at": src, "force": force}
