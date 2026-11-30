"""추론 파이프라인 공용 도구 (spec 019).

- 단계 사이에는 S3 경로만 넘긴다(상태 머신 256KB 제한, FR-003).
- 로그는 요약 한 줄 JSON만 남긴다. 원본 본문·피처 값·비밀값은 찍지 않는다(FR-019).
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from datetime import datetime

# C의 규칙 패키지 레이어는 /opt/smokestack_guard로 풀린다(012·010과 같은 처리).
_LAYER = os.environ.get("RULES_LAYER_DIR", "/opt")
if os.path.isdir(os.path.join(_LAYER, "smokestack_guard")) and _LAYER not in sys.path:
    sys.path.insert(0, _LAYER)

RESULTS_BUCKET = os.environ.get("RESULTS_BUCKET", "smokestack-tms-inference-952900391026")
RAW_BUCKET = os.environ.get("RAW_BUCKET", "smokestack-tms-raw-952900391026")
COLLECTOR_STATE_KEY = "tms_cleansys/_state/latest.json"
INFERENCE_STATE_KEY = "state/latest.json"

STAGES = ["정상", "주의", "경고", "위험", "초과"]  # 순서 있는 단계 (알림 비교용)
HOLD = "판단 보류"                                  # 순서 없음 — 비교하지 않는다
ALL_STAGES = [*STAGES, HOLD]
ITEMS = ("nox", "sox")
SLOTS = {"nox_clf": "nox", "sox_clf": "sox", "nox_reg": "nox", "sox_reg": "sox"}


def stage_rank(stage: str | None) -> int | None:
    return STAGES.index(stage) if stage in STAGES else None


def make_run_id(as_of: datetime, execution_name: str) -> str:
    """같은 기준 시각의 재실행도 파일이 따로 남도록 실행 이름 앞 8자를 붙인다. 앞 8자리는 KST 날짜."""
    return f"{as_of:%Y%m%dT%H%M}-{execution_name[:8]}"


def gold_key(kind: str, run_id: str, name: str | None = None) -> str:
    """gold/<kind>/dt=YYYY-MM-DD/<run_id>.json.gz  또는  gold/<kind>/dt=…/<run_id>/<name> (data-model §2)."""
    if kind not in ("features", "predictions", "decisions"):
        raise ValueError(f"알 수 없는 gold 경로: {kind}")
    dt = f"{run_id[0:4]}-{run_id[4:6]}-{run_id[6:8]}"
    base = f"gold/{kind}/dt={dt}/{run_id}"
    return f"{base}/{name}" if name else f"{base}.json.gz"


def _missing(err: Exception) -> bool:
    if isinstance(err, KeyError):  # 시험용 가짜 S3
        return True
    code = getattr(err, "response", {}).get("Error", {}).get("Code")
    return code in ("NoSuchKey", "404", "NotFound")


def get_json(s3, bucket: str, key: str, default=None):
    """없는 객체는 default. .gz로 끝나면 풀어서 읽는다."""
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except Exception as err:  # noqa: BLE001 - 없음만 삼키고 나머지는 다시 던진다
        if _missing(err):
            return default
        raise
    if key.endswith(".gz"):
        body = gzip.decompress(body)
    return json.loads(body)


def put_json(s3, bucket: str, key: str, obj) -> str:
    body = json.dumps(obj, ensure_ascii=False, default=str, allow_nan=False).encode("utf-8")
    if key.endswith(".gz"):
        body = gzip.compress(body)
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")
    return f"s3://{bucket}/{key}"


def split_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://"):
        raise ValueError(f"s3:// 경로가 아니다: {uri}")
    bucket, _, key = uri[5:].partition("/")
    return bucket, key


def log(stage: str, **fields) -> None:
    """요약 한 줄. 로그 검색(014)이 JSON 줄을 칸으로 나눈다."""
    print(json.dumps({"component": "tms-inference", "stage": stage, **fields}, ensure_ascii=False, default=str))
