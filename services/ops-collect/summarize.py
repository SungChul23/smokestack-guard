"""원본 → 현황판 행 (spec 020 data-model §8). 모든 날짜는 KST.

- collect_daily  수집 누락률 리포트(여러 줄 JSON) → 하루 한 행                — B
- pipeline_runs  Silver·ML-ready 실행과 계약 검사 기록 → 그날 시작한 실행마다 한 행 — C
- agent_daily    서버 로그 /tms/app/agent의 활동 줄 → 이벤트마다 한 행         — D
- cost_daily     비용 탐색기 → 서비스마다 한 행 (크레딧·환불 빼기 전 금액)       — A
- sfn_run        상태 머신 3개(추론·Silver·RDS 적재) 실행 → 실행마다 한 행          — A
원본 버킷은 읽기만 한다. 질문·답 문장은 다루지 않는다(건수·시간만).
"""
from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
MISSING_RATE_PREFIX = "reports/missing_rate"
RUN_FOLDERS = {  # 폴더 → 종류
    "ktms": "silver",
    "ktms_synth": "silver",
    "ktms_ml_ready": "ml_ready",
    "ktms_synth_ml_ready": "ml_ready",
    "ktms_ml_ready_check": "check",
}
QUERY_WAIT_SECONDS = 60
SOURCE_OUTAGES = Path(__file__).with_name("source_outages.json")  # 공단 쪽 장애 등록부(사람이 근거와 함께 적는다)
AGENT_LOG_RETENTION_DAYS = 14  # tms-app이 정한 서버 로그 보관 기간. 이보다 오래된 날은 원본이 없다


def _kst_date(iso: str | None) -> date | None:
    if not iso:
        return None
    return datetime.fromisoformat(iso).astimezone(KST).date()


def _seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    a = datetime.fromisoformat(start)
    b = datetime.fromisoformat(end)
    return (b - a).total_seconds()


# ── B: 수집 누락률 ───────────────────────────────────────────────────────────────────────


def load_outages(path: Path = SOURCE_OUTAGES) -> list[tuple[str, str]]:
    """등록부 → (시작, 끝) 칸 목록. 칸은 'YYYY-MM-DD HH:MM'(KST), 끝 포함."""
    return [(o["start"], o["end"]) for o in json.loads(path.read_text(encoding="utf-8"))]


def collect_daily(s3, raw_bucket: str, day: date, outages: list[tuple[str, str]] | None = None) -> list[dict]:
    """reports/missing_rate/date=D/report.json → tms_ops.collect_daily 한 행. 리포트가 없으면 빈 목록.

    누락 칸 중 등록된 공단 쪽 장애 구간에 든 칸은 source_outage_slots로 따로 센다(원본은 그대로, 지우지 않음).
    우리 책임 누락률 = (누락 − 장애 칸) / (기대 − 장애 칸).
    """
    outages = load_outages() if outages is None else outages
    key = f"{MISSING_RATE_PREFIX}/date={day.isoformat()}/report.json"
    try:
        body = s3.get_object(Bucket=raw_bucket, Key=key)["Body"].read()
    except s3.exceptions.NoSuchKey:
        return []
    r = json.loads(body)
    slots = r.get("slots") or {}
    expected, missing = slots.get("expected"), slots.get("missing_count")
    outage = sum(1 for m in slots.get("missing") or [] if any(a <= m <= b for a, b in outages))
    ours_expected = (expected - outage) if expected is not None else None
    ours_missing = (missing - outage) if missing is not None else None
    return [{
        "target_date": r.get("target_date_kst", day.isoformat()),
        "expected": expected,
        "missing_count": missing,
        "missing_rate": (missing / expected) if expected else None,
        "source_outage_slots": outage,
        "ours_expected": ours_expected,
        "ours_missing": ours_missing,
        "folders_in_day": r.get("folders_in_day"),
        "inspect_fail": r.get("inspect_fail"),
        "meta_missing": r.get("meta_missing"),
        "raw_missing": r.get("raw_missing"),
        "generated_at": r.get("generated_at"),
        "source_key": key,
    }]


# ── C: Silver·ML-ready·계약 검사 실행 ───────────────────────────────────────────────────────


def _list_keys(s3, bucket: str, prefix: str) -> list[str]:
    keys, token = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix, **({"ContinuationToken": token} if token else {})}
        resp = s3.list_objects_v2(**kw)
        keys += [o["Key"] for o in resp.get("Contents", [])]
        if not resp.get("IsTruncated"):
            return keys
        token = resp.get("NextContinuationToken")


def _data_source(rec: dict) -> str:
    if rec.get("data_source"):
        return rec["data_source"]
    if rec.get("expect_source"):
        return rec["expect_source"]
    return "ktms_synth" if "ktms_synth" in (rec.get("table") or "") else "ktms"


def run_row(folder: str, key: str, rec: dict) -> dict:
    rng = rec.get("range") if isinstance(rec.get("range"), dict) else {}
    violations = rec.get("violations")
    return {
        "run_folder": folder,
        "kind": RUN_FOLDERS[folder],
        "data_source": _data_source(rec),
        "table_name": rec.get("table"),
        "result": rec.get("result"),
        "range_start": rng.get("start"),
        "range_end": rng.get("end"),
        "row_count": rec.get("rows"),
        "duplicate_keys": rec.get("duplicate_keys"),
        "n_violations": len(violations) if isinstance(violations, list) else None,
        "mode": rec.get("mode"),
        "started_at": rec.get("started_at"),
        "finished_at": rec.get("finished_at"),
        "duration_s": _seconds(rec.get("started_at"), rec.get("finished_at")),
        "source_key": key,
    }


def pipeline_runs(s3, raw_bucket: str, day: date) -> list[dict]:
    """silver2/_runs/<폴더>/*.json 중 started_at이 그날(KST)인 기록 → tms_ops.pipeline_run 행.

    파일 이름이 UTC 시작 시각(YYYYMMDDTHHMMSSZ_…)으로 시작하므로, KST 하루에 걸치는 UTC 날짜 두 개만 나열한다.
    """
    utc_dates = {(datetime(day.year, day.month, day.day, tzinfo=KST) + timedelta(hours=h)).astimezone(UTC).strftime("%Y%m%d")
                 for h in (0, 23)}
    rows = []
    for folder in RUN_FOLDERS:
        for d in sorted(utc_dates):
            for key in _list_keys(s3, raw_bucket, f"silver2/_runs/{folder}/{d}"):
                rec = json.loads(s3.get_object(Bucket=raw_bucket, Key=key)["Body"].read())
                if _kst_date(rec.get("started_at")) == day:
                    rows.append(run_row(folder, key, rec))
    return sorted(rows, key=lambda r: (r["started_at"] or "", r["source_key"]))


# ── D: 에이전트 활동 ───────────────────────────────────────────────────────────────────────

AGENT_TIME_QUERY = (
    'filter log_type = "activity" '
    "| stats count(*) as n, avg(ms) as ms_avg, pct(ms, 95) as ms_p95 by event"
)
AGENT_STATUS_QUERY = (
    'filter log_type = "activity" '
    "| stats count(*) as n by event, status, action"
)


def _run_query(logs, group: str, start: int, end: int, query: str, sleep=time.sleep) -> list[dict]:
    qid = logs.start_query(logGroupName=group, startTime=start, endTime=end, queryString=query, limit=1000)["queryId"]
    waited = 0.0
    while True:
        resp = logs.get_query_results(queryId=qid)
        status = resp.get("status")
        if status == "Complete":
            return [{c["field"]: c.get("value") for c in row} for row in resp.get("results", [])]
        if status in ("Failed", "Cancelled", "Timeout", "Unknown"):
            raise RuntimeError(f"Logs Insights 쿼리 {status}")
        if waited >= QUERY_WAIT_SECONDS:
            logs.stop_query(queryId=qid)
            raise TimeoutError(f"Logs Insights 쿼리가 {QUERY_WAIT_SECONDS}초 안에 끝나지 않음")
        sleep(1.0)
        waited += 1.0


def _num(v) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except ValueError:
        return None


def agent_daily(logs, log_group: str, day: date, sleep=time.sleep) -> list[dict]:
    """그날(KST 00:00~24:00) 활동 줄 → tms_ops.agent_daily 행(이벤트마다).

    agent_ask: status가 blocked면 차단, error면 오류. ms는 질문 한 건 처리 시간.
    agent_guard: action이 BLOCKED면 차단. ms는 가드레일 처리 시간.
    """
    start = int(datetime(day.year, day.month, day.day, tzinfo=KST).timestamp())
    end = start + 86400 - 1
    # 보관 기간이 지난 날은 원본이 없다. 실패가 아니라 "기록 없음"으로 넘긴다(지난 기록 다시 만들기에서 알람이 울리지 않게)
    if (datetime.now(KST).date() - day).days > AGENT_LOG_RETENTION_DAYS:
        return []
    try:
        times = _run_query(logs, log_group, start, end, AGENT_TIME_QUERY, sleep)
        statuses = _run_query(logs, log_group, start, end, AGENT_STATUS_QUERY, sleep)
    except Exception as e:
        if type(e).__name__ == "MalformedQueryException" and "retention" in str(e).lower():
            return []
        raise
    rows = []
    for t in times:
        ev = t.get("event")
        if not ev:
            continue
        mine = [s for s in statuses if s.get("event") == ev]
        n_blocked = sum(int(_num(s.get("n")) or 0) for s in mine
                        if (s.get("status") == "blocked") or (s.get("action") == "BLOCKED"))
        n_error = sum(int(_num(s.get("n")) or 0) for s in mine if s.get("status") == "error")
        rows.append({
            "activity_date": day.isoformat(),
            "event": ev,
            "n": int(_num(t.get("n")) or 0),
            "n_blocked": n_blocked,
            "n_error": n_error,
            "latency_ms_avg": _num(t.get("ms_avg")),
            "latency_ms_p95": _num(t.get("ms_p95")),
        })
    return sorted(rows, key=lambda r: r["event"])


# ── A: 비용 ────────────────────────────────────────────────────────────────────────────


def cost_daily(ce, day: date) -> list[dict]:
    """비용 탐색기 그날 서비스별 비용 → tms_ops.cost_daily 행. 크레딧·환불을 빼기 전 금액, 0원 서비스는 뺀다."""
    resp = ce.get_cost_and_usage(
        TimePeriod={"Start": day.isoformat(), "End": (day + timedelta(days=1)).isoformat()},
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
        Filter={"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}},
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
    )
    rows = []
    for period in resp.get("ResultsByTime", []):
        for g in period.get("Groups", []):
            amount = float(g["Metrics"]["UnblendedCost"]["Amount"])
            if amount > 0:
                rows.append({"cost_date": day.isoformat(), "service": g["Keys"][0], "cost_usd": round(amount, 6)})
    return sorted(rows, key=lambda r: -r["cost_usd"])


# ── A: 상태 머신 실행 ──────────────────────────────────────────────────────────────────────

FAILED_STATUSES = ("FAILED", "TIMED_OUT", "ABORTED")


def sfn_runs(sfn, state_machine_arns: list[str], day: date) -> list[dict]:
    """상태 머신마다 그날(KST) 시작한 실행 → tms_ops.sfn_run 행. 실패면 오류 이름만 남긴다(원인 문장은 남기지 않음).

    ListExecutions는 최근 것부터 준다. 그날 시작보다 앞선 실행이 나오면 멈춘다(실행 기록은 90일 보관).
    """
    start = datetime(day.year, day.month, day.day, tzinfo=KST)
    end = start + timedelta(days=1)
    rows = []
    for arn in state_machine_arns:
        name = arn.rsplit(":", 1)[1]
        kw: dict = {"stateMachineArn": arn, "maxResults": 1000}
        done = False
        while not done:
            resp = sfn.list_executions(**kw)
            for ex in resp.get("executions", []):
                started = ex["startDate"]
                if started < start:
                    done = True
                    break
                if started >= end:
                    continue
                stopped = ex.get("stopDate")
                error = None
                if ex["status"] in FAILED_STATUSES:
                    error = sfn.describe_execution(executionArn=ex["executionArn"]).get("error")
                rows.append({
                    "run_date": day.isoformat(),
                    "state_machine": name,
                    "execution_name": ex["name"],
                    "status": ex["status"],
                    "started_at": started.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
                    "stopped_at": stopped.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S") if stopped else None,
                    "duration_s": (stopped - started).total_seconds() if stopped else None,
                    "error": error,
                })
            if not done:
                kw["nextToken"] = resp.get("nextToken")
                done = not kw["nextToken"]
    return sorted(rows, key=lambda r: (r["state_machine"], r["started_at"]))
