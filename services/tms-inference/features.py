"""② 피처와 판정 대상 (spec 019 FR-005~FR-008, research R1).

Bronze 최근 몇 시간 → C의 to_silver(012 load.read_recent 그대로) → C의 to_inference_features(PR #61).
판정 대상은 피처가 나온 행만이 아니다. 창 안에 nox·sox 행이 있는 굴뚝·항목 전부를 기준 시각(as_of)에 대해 남긴다.
  - as_of에 ok 행 + 피처 있음        → inference_eligible은 #61 결과 그대로
  - as_of에 상태 이상 행(점검 등)     → status 유지, features 없음
  - as_of에 행이 없음(늦음·끊김)      → status "missing"
not_monitored(기준치 없음 = 그 항목을 재지 않음)는 판정 대상이 아니다.

SOx 부분 이력 (E PR #100, 회의 결정: SOx 분류는 최근 6칸 중 빈칸이 있어도 추론):
  SOx · 6칸 미달(inference_eligible=false) · 현재·30분 전 관측 ok · 현재 비율 < 90 · 관측 칸 기준치 같음
  → 같은 Silver 행에서 최근 6칸 증빙 history를 붙인다(현재, -30 … -150분). ok가 아닌 칸·없는 칸은 null
    (피처 쪽에서도 그 lag가 null이므로 일치). unit은 K-TMS Silver에 칼럼이 없어 학습과 같이 "ppm"으로 둔다.
  조건이 안 맞으면 history를 붙이지 않는다(E 코드가 거부하므로) → 판정은 판단 보류.
"""
from __future__ import annotations

import os
import time
from datetime import UTC, datetime

import common

FEATURE_HOURS = float(os.environ.get("FEATURE_HOURS", "4"))
MISSING = "missing"
PARTIAL_ITEM = "sox"
HISTORY_SLOTS = 6
ENTRY_PCT = 90.0
KST = "+09:00"


def partial_history(slots: dict, as_of) -> list | None:
    """최근 6칸 증빙. slots: {ts_kst: Silver 행}. E의 검사(_validate_history)를 통과할 모양이 아니면 None."""
    import math

    import pandas as pd

    hist, standard = [], None
    for i in range(HISTORY_SLOTS):
        t = as_of - pd.Timedelta(minutes=30 * i)
        r = slots.get(t)
        ok = (r is not None and r["status"] == "ok"
              and all(isinstance(v, float) and math.isfinite(v) for v in (r["value"], r["limit"], r["ratio"]))
              and r["limit"] > 0)
        if not ok:
            hist.append(None)
            continue
        if standard is None:
            standard = r["limit"]
        elif r["limit"] != standard:
            return None  # 150분 안에 기준치가 바뀜
        hist.append({"as_of": t.isoformat() + KST, "ratio_pct": float(r["ratio"] * 100), "measure_value": float(r["value"]),
                     "standard_value": float(r["limit"]), "status": "ok", "unit": "ppm"})
    if hist[0] is None or hist[1] is None or all(h is not None for h in hist):
        return None  # 현재·30분 전이 없거나, 빈칸이 없음(그건 완전 이력)
    if hist[0]["ratio_pct"] >= ENTRY_PCT:
        return None  # 분류는 90% 미만에서만
    return hist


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

    by_key = {}  # 부분 이력 후보만 시각별 Silver 행 (SOx · 현재 ok · 6칸 미달)
    for k in {(k[0], k[1]) for k in feats.index if k[1] == PARTIAL_ITEM and not bool(feats.loc[k, "inference_eligible"])}:
        part = df[(df["stack_key"] == k[0]) & (df["item"] == k[1])]
        by_key[k] = {r.ts_kst: {"status": r.status, "value": float(r.value), "limit": float(r.limit), "ratio": float(r.ratio)}
                     for r in part.itertuples(index=False)}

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
        if k in by_key and status == "ok":
            hist = partial_history(by_key[k], as_of)
            if hist is not None:
                rows[-1]["history"] = hist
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
    n_partial = sum("history" in r for r in rows)
    statuses: dict[str, int] = {}
    for r in rows:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    common.log("features", run_id=run_id, as_of=as_of, snapshots=info["snapshots"], n_targets=len(rows),
               n_eligible=n_eligible, n_partial=n_partial, statuses=statuses, ms=round((time.monotonic() - t0) * 1000))
    return {"run_id": run_id, "as_of": as_of.isoformat(), "features_uri": uri,
            "n_targets": len(rows), "n_eligible": n_eligible, "n_partial": n_partial}
