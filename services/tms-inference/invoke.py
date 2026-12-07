"""③ 모델 호출 (spec 019 FR-009~FR-013, 계약 contracts/inference-endpoint.md).

활성 슬롯(추론 코드·모델 경로가 채워진 것)만 부른다. 슬롯이 없으면 "건너뜀"으로 성공한다.
- 요청·응답 모양은 E의 추론 코드(PR #100 services/ml-inference/inference.py)를 따른다(계약 §2·§3):
  요청 {"rows": [{stack_key, item, as_of(+09:00), feature_valid, inference_eligible, features(22)}]},
  응답 {"predictions": [{stack_key, item, as_of, model_id, ...}]}.
- 슬롯 항목(nox/sox)과 같고 추론 조건(inference_eligible)을 만족하는 행만 보낸다.
  분류 슬롯은 현재 비율 < 90 행만 보낸다(분류 모델은 90% 미만에서 미래 진입을 예측하도록 학습, E 코드도 90% 이상이 섞이면 묶음 전체를 거부).
- SOx 부분 이력 행(features가 history를 붙인 행)은 sox_clf 슬롯에만, 완전 이력 행과 **따로 묶어** 보낸다.
  E 코드는 한 행만 이상해도 묶음 전체를 거부하므로, 부분 이력 묶음이 실패해도 완전 이력 결과는 남긴다.
- 응답의 as_of는 우리 키 measured_at(시간대 없는 KST)으로 되돌려 저장한다. 판정·저장 단계는 measured_at으로 짝을 맞춘다.
- 500행씩 나눠 보내고, 일시 오류는 3번까지 다시 시도한다(research R5).
- 응답은 해석하지 않고 슬롯별 파일로 보관한다(gold/predictions/). 판정은 ④ decide가 한다.
- 한 슬롯이 실패해도 다른 슬롯은 계속한다. 실패한 슬롯은 판정에서 "결과 없음"으로 다뤄진다.
"""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import common

CHUNK = 500
ATTEMPTS = 3
RETRY_CODES = {"ThrottlingException", "ModelNotReadyException", "ServiceUnavailable", "InternalFailure",
               "ServiceUnavailableException", "InternalServerException"}
KEY = ("stack_key", "item", "as_of")
KST = "+09:00"
ENTRY_PCT = 90.0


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


def request_rows(rows: list[dict], item: str, kind: str) -> list[dict]:
    """계약 §2(#100 형식)의 행 모양. 피처는 이름 붙은 22개, 값이 없으면 null."""
    out = []
    for r in rows:
        if r["item"] != item or not r.get("inference_eligible") or not r.get("features"):
            continue
        if kind == "clf" and (r.get("ratio_pct") is None or r["ratio_pct"] >= ENTRY_PCT):
            continue
        feats = {c: common.num(r["features"].get(c)) for c in common.FEATURE_COLUMNS}
        out.append({"stack_key": r["stack_key"], "item": r["item"], "as_of": r["measured_at"] + KST,
                    "feature_valid": True, "inference_eligible": True, "features": feats})
    return out


PARTIAL_SLOTS = {"sox_clf"}  # E: 부분 이력은 SOx 분류만(S3-C partial-history-tw-v2, S5.1-C sox-partial-v2 같은 정책)


def partial_rows(rows: list[dict], slot: str) -> list[dict]:
    """계약 §2 부분 이력 행: feature_valid·inference_eligible=false, 빈 칸 피처는 null, history 6칸."""
    if slot not in PARTIAL_SLOTS:
        return []
    out = []
    for r in rows:
        if r["item"] != common.SLOTS[slot] or "history" not in r or not r.get("features"):
            continue
        feats = {c: common.num(r["features"].get(c)) for c in common.FEATURE_COLUMNS}
        out.append({"stack_key": r["stack_key"], "item": r["item"], "as_of": r["measured_at"] + KST,
                    "feature_valid": False, "inference_eligible": False, "features": feats, "history": r["history"]})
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
    """계약 §3: 보낸 행과 같은 키(stack_key·item·as_of)의 행이 같은 수만큼, 모든 행에 같은 model_id."""
    if not isinstance(resp, dict) or not isinstance(resp.get("predictions"), list):
        raise SlotError("응답에 predictions가 없다")
    preds = resp["predictions"]
    want = sorted(tuple(r[k] for k in KEY) for r in sent)
    got = sorted(tuple(p.get(k) for k in KEY) for p in preds)
    if want != got:
        raise SlotError(f"응답 행이 요청과 다르다 (보냄 {len(sent)}, 받음 {len(preds)})")
    ids = {p.get("model_id") for p in preds}
    if len(ids) != 1 or not next(iter(ids)):
        raise SlotError(f"응답 행의 model_id가 없거나 여러 개다: {sorted(map(str, ids))}")
    for p in preds:  # 우리 키로 되돌림 (decide·save는 measured_at으로 짝을 맞춘다)
        p["measured_at"] = p["as_of"].removesuffix(KST)
    return ids.pop(), preds


def run_slot(runtime, slot: str, cfg: dict, rows: list[dict], sleep=time.sleep) -> dict:
    """슬롯 하나: 묶음마다 호출 → 응답 합치기. 반환 {model_id, predictions}."""
    model_ids, preds = set(), []
    for i in range(0, len(rows), CHUNK):
        sent = rows[i:i + CHUNK]
        resp = call(runtime, cfg["endpoint"], {"rows": sent}, sleep)
        model_id, got = check_response(resp, sent)
        model_ids.add(model_id)
        preds.extend(got)
    if len(model_ids) > 1:
        raise SlotError(f"묶음마다 model_id가 다르다: {sorted(model_ids)}")
    return {"model_id": model_ids.pop() if model_ids else None, "predictions": preds}


def _one_slot(runtime, s3, run_id: str | None, slot: str, cfg: dict, feature_rows: list[dict], sleep) -> dict:
    """슬롯 하나: 완전 이력 묶음 → (있으면) 부분 이력 묶음 → 응답을 gold/predictions/<슬롯>.json으로. 예외를 밖으로 내지 않는다."""
    s0 = time.monotonic()
    rows = request_rows(feature_rows, cfg["item"], common.slot_kind(slot))
    partial = partial_rows(feature_rows, slot)
    if not rows and not partial:
        return {"status": "skipped", "rows": 0, "reason": "no_eligible_rows"}
    info, model_ids, preds = {"rows": len(rows)}, set(), []
    try:
        if rows:
            body = run_slot(runtime, slot, cfg, rows, sleep)
            model_ids.add(body["model_id"])
            preds.extend(body["predictions"])
        info["status"] = "ok"
    except Exception as err:  # noqa: BLE001 - 슬롯 하나 실패는 기록하고 다른 슬롯은 그대로
        info.update(status="failed", error=f"{type(err).__name__}: {str(err)[:200]}")
    if partial:  # 부분 이력은 따로: 실패해도 완전 이력 결과는 그대로
        info["partial_rows"] = len(partial)
        try:
            body = run_slot(runtime, slot, cfg, partial, sleep)
            if model_ids and body["model_id"] not in model_ids:
                raise SlotError(f"부분 이력 model_id가 다르다: {body['model_id']}")
            model_ids.add(body["model_id"])
            preds.extend(body["predictions"])
            info["partial_status"] = "ok"
        except Exception as err:  # noqa: BLE001
            info.update(partial_status="failed", partial_error=f"{type(err).__name__}: {str(err)[:200]}")
        if not rows and info["partial_status"] == "ok":
            info["status"] = "ok"
    try:
        if preds:
            model_id = model_ids.pop()
            info["model_id"] = model_id
            info["uri"] = common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("predictions", run_id, f"{slot}.json"),
                                          {"model_id": model_id, "predictions": preds})
    except Exception as err:  # noqa: BLE001 - 저장 실패도 그 슬롯만 실패로
        info.update(status="failed", error=f"{type(err).__name__}: {str(err)[:200]}")
    info["ms"] = round((time.monotonic() - s0) * 1000)
    return info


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

    # 슬롯마다 엔드포인트가 따로라 동시에 부른다(T050, 2026-12-04). 서버리스 콜드 스타트(약 22초)를 슬롯 수만큼
    # 기다리지 않는다. boto3 클라이언트는 스레드 사이에 같이 써도 된다. 슬롯 하나가 실패해도 나머지는 그대로다.
    with ThreadPoolExecutor(max_workers=len(slots)) as pool:
        futures = {slot: pool.submit(_one_slot, runtime, s3, run_id, slot, cfg, features["rows"], sleep)
                   for slot, cfg in sorted(slots.items())}
    out = {slot: f.result() for slot, f in futures.items()}

    statuses = {v["status"] for v in out.values()}
    result = "ok" if statuses <= {"ok", "skipped"} and "ok" in statuses else (
        "partial" if "ok" in statuses else "failed")
    common.log("invoke", run_id=run_id, result=result, slots={k: v["status"] for k, v in out.items()},
               ms=round((time.monotonic() - t0) * 1000))
    return {"slots": out, "result": result}
