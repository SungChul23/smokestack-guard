"""연기 라이브(B, spec 105·022) → 현황판 행 (spec 020 data-model §8, R16). 모든 날짜는 KST.

- smoke_live_daily  카메라마다 하루 한 행: 분석한 분, 경보 수, 송출·시청 시간, 송출 효율 재료
- smoke_event       그날 확정된 경보마다 한 행 (사진 경로·URL은 남기지 않는다)
- smoke_viewers_5m  카메라마다 5분 칸 한 행: 동시 시청(최대·평균), 송출·시청 초

원천은 읽기만 한다: 기록 버킷 smoke-live/<camera>/{runs,events}/, CloudWatch AWS/IVS 지표, SSM 설정 smoke-live-cameras.
사람별 시청 기록은 없다(IVS 지표는 수만 준다).
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
PREFIX = "smoke-live"
TS_FMT = "%Y-%m-%d %H:%M:%S"  # Athena timestamp로 읽히는 KST 문자열


def _day_range(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=KST)
    return start, start + timedelta(days=1)


def _kst(iso: str | None) -> str | None:
    if not iso:
        return None
    return datetime.fromisoformat(iso).astimezone(KST).strftime(TS_FMT)


def load_cameras(ssm, param_name: str) -> dict[str, dict]:
    """SSM 설정(JSON, 카메라 ID → channel_arn·name·playback_url) → {camera: {"channel_id", "name"}}. 순서 유지."""
    raw = json.loads(ssm.get_parameter(Name=param_name)["Parameter"]["Value"])
    return {cam: {"channel_id": v["channel_arn"].rsplit("/", 1)[1], "name": v.get("name", cam)} for cam, v in raw.items()}


# ── S3 기록: 분석한 분 · 경보 ─────────────────────────────────────────────────────────────


def _run_started(run_id: str) -> datetime | None:
    """run_id 끝의 UTC 시각(…-20261209T072744Z) → datetime. 모양이 다르면 None(그 run은 거르지 않는다)."""
    try:
        return datetime.strptime(run_id.rsplit("-", 1)[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except (IndexError, ValueError):
        return None


def _paginate(s3, **kw):
    while True:
        resp = s3.list_objects_v2(**kw)
        yield resp
        if not resp.get("IsTruncated"):
            return
        kw["ContinuationToken"] = resp["NextContinuationToken"]


def analysis_minutes(s3, bucket: str, camera: str, day: date) -> tuple[int, int]:
    """그날(KST) 시계열 파일이 있는 분의 수와 run 수. 시계열은 run마다 분 단위 파일(runs/<run>/series/<UTC YYYYMMDDTHHMM>.jsonl)."""
    start, end = _day_range(day)
    base = f"{PREFIX}/{camera}/runs/"
    run_ids = [p["Prefix"][len(base):-1]
               for resp in _paginate(s3, Bucket=bucket, Prefix=base, Delimiter="/")
               for p in resp.get("CommonPrefixes", [])]
    utc_days = sorted({start.astimezone(UTC).strftime("%Y%m%d"), (end - timedelta(minutes=1)).astimezone(UTC).strftime("%Y%m%d")})
    minutes, runs = set(), set()
    for run_id in run_ids:
        started = _run_started(run_id)
        if started is not None and started >= end:
            continue
        for d in utc_days:
            for resp in _paginate(s3, Bucket=bucket, Prefix=f"{base}{run_id}/series/{d}"):
                for o in resp.get("Contents", []):
                    stamp = o["Key"].rsplit("/", 1)[1].split(".", 1)[0]
                    at = datetime.strptime(stamp, "%Y%m%dT%H%M").replace(tzinfo=UTC)
                    if start <= at < end:
                        minutes.add(at)
                        runs.add(run_id)
    return len(minutes), len(runs)


def events(s3, bucket: str, camera: str, day: date) -> list[dict]:
    """그날(KST) 확정된 경보 → smoke_event 행. 파일은 확정·종료 때 덮어쓰므로 그날 0시 이후 고친 파일만 읽는다."""
    start, end = _day_range(day)
    rows = []
    for resp in _paginate(s3, Bucket=bucket, Prefix=f"{PREFIX}/{camera}/events/"):
        for o in resp.get("Contents", []):
            if o["LastModified"] < start:
                continue
            ev = json.loads(s3.get_object(Bucket=bucket, Key=o["Key"])["Body"].read())
            confirmed = ev.get("confirmed_at")
            if not confirmed:
                continue
            at = datetime.fromisoformat(confirmed)
            if not start <= at < end:
                continue
            rows.append({
                "event_date": day.isoformat(),
                "camera": camera,
                "event_id": ev.get("event_id"),
                "run_id": ev.get("run_id"),
                "state": ev.get("state"),
                "start_at": _kst(ev.get("start_at")),
                "confirmed_at": _kst(confirmed),
                "end_at": _kst(ev.get("end_at")),
                "duration_s": ev.get("duration_s"),
                "area_at_confirm": ev.get("area_at_confirm"),
                "max_area": ev.get("max_area"),
                "mean_area": ev.get("mean_area"),
                "ended_by": ev.get("ended_by"),
                "has_snapshot": 1 if ev.get("snapshot") else 0,
            })
    return sorted(rows, key=lambda r: r["confirmed_at"])


# ── CloudWatch AWS/IVS: 송출·시청 ────────────────────────────────────────────────────────

METRICS = (  # (id 접미사, 지표, 통계, 주기)
    ("v5max", "ConcurrentViews", "Maximum", 300),
    ("v5avg", "ConcurrentViews", "Average", 300),
    ("in5", "LiveInputTime", "Sum", 300),
    ("out5", "LiveDeliveredTime", "Sum", 300),
    ("v1max", "ConcurrentViews", "Maximum", 60),
    ("in1", "LiveInputTime", "Sum", 60),
)


def ivs_metrics(cw, cameras: dict[str, dict], day: date) -> dict[str, dict[str, dict[datetime, float]]]:
    """카메라 → 접미사 → {칸 시작(UTC): 값}. 1분 값은 15일, 5분 값은 63일 보관(그보다 오래된 날은 비거나 거칠다)."""
    start, end = _day_range(day)
    queries, ids = [], {}
    for i, (cam, c) in enumerate(cameras.items()):
        for suffix, name, stat, period in METRICS:
            qid = f"c{i}{suffix}"
            ids[qid] = (cam, suffix)
            queries.append({"Id": qid, "ReturnData": True, "MetricStat": {
                "Metric": {"Namespace": "AWS/IVS", "MetricName": name,
                           "Dimensions": [{"Name": "Channel", "Value": c["channel_id"]}]},
                "Period": period, "Stat": stat}})
    out: dict = {cam: {s[0]: {} for s in METRICS} for cam in cameras}
    kw = {"MetricDataQueries": queries, "StartTime": start, "EndTime": end, "ScanBy": "TimestampAscending"}
    while queries:
        resp = cw.get_metric_data(**kw)
        for r in resp.get("MetricDataResults", []):
            cam, suffix = ids[r["Id"]]
            out[cam][suffix].update(zip(r.get("Timestamps", []), r.get("Values", [])))
        if not resp.get("NextToken"):
            break
        kw["NextToken"] = resp["NextToken"]
    return out


def viewers_5m(cam: str, m: dict[str, dict[datetime, float]], day: date) -> list[dict]:
    rows = []
    for t in sorted(set(m["v5max"]) | set(m["in5"]) | set(m["out5"])):
        rows.append({
            "view_date": day.isoformat(),
            "camera": cam,
            "bucket_at": t.astimezone(KST).strftime(TS_FMT),
            "views_max": int(m["v5max"].get(t, 0)),
            "views_avg": round(m["v5avg"].get(t, 0.0), 2),
            "input_s": round(m["in5"].get(t, 0.0), 1),
            "delivered_s": round(m["out5"].get(t, 0.0), 1),
        })
    return rows


def daily_row(cam: str, name: str, m: dict, minutes: int, runs: int, evs: list[dict], day: date) -> dict:
    """송출 효율 재료: 송출한 초 중 그 1분에 시청자가 1명 이상이던 초. 효율 = watched_broadcast_s ÷ broadcast_s."""
    areas = [a for e in evs for a in (e["max_area"], e["area_at_confirm"]) if a is not None]
    return {
        "live_date": day.isoformat(),
        "camera": cam,
        "camera_name": name,
        "analysis_minutes": minutes,
        "runs": runs,
        "events_confirmed": len(evs),
        "max_area": max(areas) if areas else None,
        "broadcast_s": round(sum(m["in1"].values()), 1),
        "watched_broadcast_s": round(sum(v for t, v in m["in1"].items() if m["v1max"].get(t, 0) >= 1), 1),
        "delivered_s": round(sum(m["out5"].values()), 1),
        "peak_views": int(max(m["v5max"].values(), default=0)),
    }


def collect(s3, cw, ssm, bucket: str, param_name: str, day: date) -> dict[str, list[dict]]:
    """하루치 세 표를 한 번에 만든다 (원천을 한 번만 읽는다)."""
    cameras = load_cameras(ssm, param_name)
    metrics = ivs_metrics(cw, cameras, day)
    out = {"smoke_live_daily": [], "smoke_event": [], "smoke_viewers_5m": []}
    for cam, c in cameras.items():
        evs = events(s3, bucket, cam, day)
        minutes, runs = analysis_minutes(s3, bucket, cam, day)
        out["smoke_event"] += evs
        out["smoke_viewers_5m"] += viewers_5m(cam, metrics[cam], day)
        out["smoke_live_daily"].append(daily_row(cam, c["name"], metrics[cam], minutes, runs, evs, day))
    return out
