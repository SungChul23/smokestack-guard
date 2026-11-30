"""③ 모델 호출 (spec 019 FR-009~FR-013, 계약 contracts/inference-endpoint.md).

활성 슬롯(추론 코드·모델 경로가 채워진 것)만 부른다. 슬롯이 없으면 "건너뜀"으로 성공한다.
- 슬롯 항목(nox/sox)과 같고 추론 조건(inference_eligible)을 만족하는 행만 보낸다(계약 §2).
- 500행씩 나눠 보내고, 일시 오류는 3번까지 다시 시도한다(research R5).
- 응답은 해석하지 않고 슬롯별 파일로 보관한다(gold/predictions/). 판정은 ④ decide가 한다.
- 한 슬롯이 실패해도 다른 슬롯은 계속한다. 실패한 슬롯은 판정에서 "결과 없음"으로 다뤄진다.
"""
from __future__ import annotations

import json
import os
import time

import common

CHUNK = 500
ATTEMPTS = 3
RETRY_CODES = {"ThrottlingException", "ModelNotReadyException", "ServiceUnavailable", "InternalFailure",
               "ServiceUnavailableException", "InternalServerException"}
KEY = ("stack_key", "item", "measured_at")


class SlotError(Exception):
    """슬롯 하나를 실패로 표시할 오류 (응답 형식이 계약과 다름 등)."""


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


def request_rows(rows: list[dict], item: str) -> list[dict]:
    """계약 §2의 행 모양. 피처는 이름 붙은 22개, 값이 없으면 null."""
    out = []
    for r in rows:
        if r["item"] != item or not r.get("inference_eligible") or not r.get("features"):
            continue
        feats = {c: common.num(r["features"].get(c)) for c in common.FEATURE_COLUMNS}
        out.append({"stack_key": r["stack_key"], "item": r["item"], "measured_at": r["measured_at"], "features": feats})
    return out


def _retryable(err: Exception) -> bool:
    code = getattr(err, "response", {}).get("Error", {}).get("Code")
    if code in RETRY_CODES:
        return True
    name = type(err).__name__  # botocore 연결·읽기 시간 초과 (콜드 스타트)
    return name in {"ReadTimeoutError", "ConnectTimeoutError", "EndpointConnectionError", "ConnectionClosedError"}


def call(runtime, endpoint: str, body: dict, sleep=time.sleep) -> dict:
    """한 묶음 호출. 일시 오류만 다시 시도한다."""
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    for attempt in range(1, ATTEMPTS + 1):
        try:
            res = runtime.invoke_endpoint(EndpointName=endpoint, ContentType="application/json",
                                          Accept="application/json", Body=data)
            return json.loads(res["Body"].read())
        except Exception as err:  # noqa: BLE001 - 일시 오류만 다시, 나머지는 슬롯 실패로
            if attempt == ATTEMPTS or not _retryable(err):
                raise
            sleep(2 ** attempt)
    raise AssertionError("오지 않는다")


def check_response(resp: dict, sent: list[dict]) -> tuple[str, list[dict]]:
    """계약 §3: model_id가 있고, 보낸 행과 같은 키의 행이 같은 수만큼 와야 한다."""
    if not isinstance(resp, dict) or not resp.get("model_id") or not isinstance(resp.get("predictions"), list):
        raise SlotError("응답에 model_id 또는 predictions가 없다")
    preds = resp["predictions"]
    want = sorted(tuple(r[k] for k in KEY) for r in sent)
    got = sorted(tuple(p.get(k) for k in KEY) for p in preds)
    if want != got:
        raise SlotError(f"응답 행이 요청과 다르다 (보냄 {len(sent)}, 받음 {len(preds)})")
    return resp["model_id"], preds


def run_slot(runtime, slot: str, cfg: dict, rows: list[dict], as_of: str, sleep=time.sleep) -> dict:
    """슬롯 하나: 묶음마다 호출 → 응답 합치기. 반환 {model_id, predictions}."""
    model_ids, preds = set(), []
    for i in range(0, len(rows), CHUNK):
        sent = rows[i:i + CHUNK]
        resp = call(runtime, cfg["endpoint"], {"slot": slot, "as_of": as_of, "rows": sent}, sleep)
        model_id, got = check_response(resp, sent)
        model_ids.add(model_id)
        preds.extend(got)
    if len(model_ids) > 1:
        raise SlotError(f"묶음마다 model_id가 다르다: {sorted(model_ids)}")
    return {"model_id": model_ids.pop() if model_ids else None, "predictions": preds}


def handler(event, context=None, s3=None, runtime=None, sleep=time.sleep):
    t0 = time.monotonic()
    run_id = event.get("run_id")
    slots = active_slots()
    if not slots:
        common.log("invoke", run_id=run_id, result="skipped_no_model", ms=round((time.monotonic() - t0) * 1000))
        return {"slots": {}, "result": "skipped_no_model"}

    if s3 is None:
        import boto3

        s3 = boto3.client("s3")
    if runtime is None:
        import boto3
        from botocore.config import Config

        # 서버리스 콜드 스타트(수십 초)를 기다리고, 다시 시도는 위에서 직접 한다
        runtime = boto3.client("sagemaker-runtime", config=Config(read_timeout=70, retries={"max_attempts": 0}))
    features = common.get_json(s3, *common.split_uri(event["features_uri"]))
    if features is None:
        raise RuntimeError(f"피처 파일이 없다: {event['features_uri']}")

    out = {}
    for slot, cfg in sorted(slots.items()):
        s0 = time.monotonic()
        rows = request_rows(features["rows"], cfg["item"])
        if not rows:
            out[slot] = {"status": "skipped", "rows": 0, "reason": "no_eligible_rows"}
            continue
        try:
            body = run_slot(runtime, slot, cfg, rows, features["as_of"], sleep)
            uri = common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("predictions", run_id, f"{slot}.json"), body)
            out[slot] = {"status": "ok", "rows": len(rows), "uri": uri, "model_id": body["model_id"]}
        except Exception as err:  # noqa: BLE001 - 슬롯 하나 실패는 기록하고 다음 슬롯으로
            out[slot] = {"status": "failed", "rows": len(rows), "error": f"{type(err).__name__}: {str(err)[:200]}"}
        out[slot]["ms"] = round((time.monotonic() - s0) * 1000)

    statuses = {v["status"] for v in out.values()}
    result = "ok" if statuses <= {"ok", "skipped"} and "ok" in statuses else (
        "partial" if "ok" in statuses else "failed")
    common.log("invoke", run_id=run_id, result=result, slots={k: v["status"] for k, v in out.items()},
               ms=round((time.monotonic() - t0) * 1000))
    return {"slots": out, "result": result}
