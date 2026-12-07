"""추론 파이프라인 공용 도구 (spec 019).

- 단계 사이에는 S3 경로만 넘긴다(상태 머신 256KB 제한, FR-003).
- 로그는 요약 한 줄 JSON만 남긴다. 원본 본문·피처 값·비밀값은 찍지 않는다(FR-019).
"""
from __future__ import annotations

import gzip
import json
import math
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
# 슬롯 → 물질. 이름이 _clf로 끝나면 분류, _reg로 끝나면 회귀(현황판 뷰도 이 끝말로 나눈다).
# {item}_reg는 직접 회귀(판정 행의 pred_ratio_60m), {item}_delta_reg는 변화량 회귀(2026-12-04 추가, 예측 기록·채점만).
SLOTS = {"nox_clf": "nox", "sox_clf": "sox", "nox_reg": "nox", "sox_reg": "sox",
         "nox_delta_reg": "nox", "sox_delta_reg": "sox"}
# 부분 이력(6칸 부족) 행을 따로 보내는 슬롯. E: SOx 분류만(S3-C partial-history-tw-v2, S5.1-C sox-partial-v2 같은 정책)
PARTIAL_SLOTS = {"sox_clf"}


def prediction_uri(slot: str, info: dict) -> str | None:
    """호출 결과 → 읽을 예측 파일 경로. 완전 이력이 성공했거나, 부분 이력 슬롯에서 부분 이력이 성공했으면 쓴다.
    판정(④)과 저장(⑤)이 같은 규칙을 써야 판정에 쓴 예측이 ml.prediction·채점에서 빠지지 않는다."""
    ok = info.get("status") == "ok" or (slot in PARTIAL_SLOTS and info.get("partial_status") == "ok")
    return info.get("uri") if ok else None


def slot_kind(slot: str) -> str:
    """슬롯 이름 → clf | reg (가운데 말이 있어도 끝말로 정한다)."""
    if slot.endswith("_clf"):
        return "clf"
    if slot.endswith("_reg"):
        return "reg"
    raise ValueError(f"슬롯 종류를 알 수 없다: {slot}")

# 엔드포인트로 보내는 피처 22개 (계약 inference-endpoint.md §2, PR #61 결과의 칸 이름 그대로)
FEATURE_COLUMNS = [
    "ratio_pct", "headroom_pct",
    "ratio_lag_30m", "ratio_lag_60m", "ratio_lag_90m", "ratio_lag_120m", "ratio_lag_150m",
    "ratio_diff_30m", "ratio_diff_60m", "ratio_acceleration",
    "ratio_rolling_mean_1h", "ratio_rolling_mean_3h", "ratio_rolling_std_3h", "ratio_rolling_max_3h",
    "ratio_range_3h", "ratio_slope_3h", "rise_count_3h",
    "hour_sin", "hour_cos", "month_sin", "month_cos", "day_of_week",
]


def num(v) -> float | None:
    """NaN·None·pandas NA → None, 그 밖에는 float. JSON에 NaN을 쓰지 않는다(계약 §2)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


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
    obj = json.loads(body)
    # 상태 머신의 aws-sdk:s3:putObject는 Body 문자열을 한 번 더 JSON 문자열로 감싸 쓴다(state/latest.json).
    # 감싸진 문자열이면 한 번 더 푼다. 그래도 객체·목록이 아니면 형식 오류다.
    if isinstance(obj, str):
        obj = json.loads(obj)
    if not isinstance(obj, (dict, list)):
        raise ValueError(f"JSON 객체가 아니다: s3://{bucket}/{key}")
    return obj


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
    """요약 한 줄. 로그 검색(014)이 JSON 줄을 json.* 칸으로 나눈다.
    칸 이름은 logs-pipeline-* 의 다른 서비스와 형이 같아야 한다(다르면 문서가 거부됨).
    예: json.changed는 수집기가 참·거짓으로 쓴다 → 우리는 n_changed."""
    print(json.dumps({"component": "tms-inference", "stage": stage, **fields}, ensure_ascii=False, default=str))
