"""② 피처와 판정 대상 (spec 019 FR-005~FR-008, research R1).

Bronze 최근 몇 시간 → C의 to_silver(012 load.read_recent 그대로) → C의 to_inference_features(PR #61).
판정 대상은 피처가 나온 행만이 아니다. 창 안에 nox·sox 행이 있는 굴뚝·항목 전부를 기준 시각(as_of)에 대해 남긴다.
  - as_of에 ok 행 + 피처 있음        → inference_eligible은 #61 결과 그대로
  - as_of에 상태 이상 행(점검 등)     → status 유지, features 없음
  - as_of에 행이 없음(늦음·끊김)      → status "missing"
not_monitored(기준치 없음 = 그 항목을 재지 않음)는 판정 대상이 아니다.
"""
from __future__ import annotations

import os
import time
from datetime import UTC, datetime

import common

FEATURE_HOURS = float(os.environ.get("FEATURE_HOURS", "4"))
MISSING = "missing"


def build_targets(silver) -> tuple[datetime | None, list[dict]]:
    """Silver 행 → (as_of, 판정 대상 행 목록). C 함수는 고치지 않고 부른다."""
    import pandas as pd
    from smokestack_guard.silver.ml_ready_inference import to_inference_features

    if silver.empty:
        return None, []
    df = silver[silver["item"].isin(common.ITEMS) & (silver["status"] != "not_monitored")]
    if df.empty:
        return None, []
    df = df.assign(
        stack_key=df["area_nm"] + "|" + df["fact_manage_nm"] + "|" + df["stack_code"],
        ts_kst=pd.to_datetime(df["ts_kst"]),
    )
    as_of = df["ts_kst"].max()
    current = df[df["ts_kst"] == as_of].set_index(["stack_key", "item"])
    seen = df[["stack_key", "item"]].drop_duplicates().sort_values(["stack_key", "item"])

    feats = to_inference_features(silver, as_of=as_of, data_source="ktms")
    feats = feats[feats["item_code"].isin(common.ITEMS)].set_index(["stack_code", "item_code"])

    rows = []
    for key in seen.itertuples(index=False):
        k = (key.stack_key, key.item)
        cur = current.loc[k] if k in current.index else None
        feat = feats.loc[k] if k in feats.index else None
        status = cur["status"] if cur is not None else MISSING
        rows.append({
            "stack_key": key.stack_key,
            "item": key.item,
            "measured_at": as_of.isoformat(),
            "status": status,
            "ratio_pct": common.num(cur["ratio"] * 100) if cur is not None and status == "ok" else None,
            "inference_eligible": bool(feat["inference_eligible"]) if feat is not None else False,
            "features": {c: common.num(feat[c]) for c in common.FEATURE_COLUMNS} if feat is not None else None,
        })
    return as_of.to_pydatetime(), rows


def handler(event, context=None, s3=None, now: datetime | None = None):
    import load

    t0 = time.monotonic()
    if s3 is None:
        import boto3

        s3 = boto3.client("s3")
    now = now or datetime.now(UTC)
    silver, info = load.read_recent(common.RAW_BUCKET, now, FEATURE_HOURS, s3)
    as_of, rows = build_targets(silver)
    if as_of is None:
        common.log("features", n_targets=0, snapshots=info["snapshots"], ms=round((time.monotonic() - t0) * 1000))
        return {"run_id": None, "as_of": None, "features_uri": None, "n_targets": 0, "n_eligible": 0}

    run_id = common.make_run_id(as_of, event["execution"])
    uri = common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("features", run_id),
                          {"run_id": run_id, "as_of": as_of.isoformat(), "source": info, "rows": rows})
    n_eligible = sum(r["inference_eligible"] for r in rows)
    statuses: dict[str, int] = {}
    for r in rows:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    common.log("features", run_id=run_id, as_of=as_of, snapshots=info["snapshots"], n_targets=len(rows),
               n_eligible=n_eligible, statuses=statuses, ms=round((time.monotonic() - t0) * 1000))
    return {"run_id": run_id, "as_of": as_of.isoformat(), "features_uri": uri,
            "n_targets": len(rows), "n_eligible": n_eligible}
