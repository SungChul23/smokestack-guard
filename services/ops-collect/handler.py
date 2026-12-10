"""팀 운영 현황판 요약 수집 Lambda (spec 020 research R12).

매일 10:00 KST에 전날(KST) 하루를 종류별로 요약해, 현황판 버킷에 한 줄 JSON(JSONL)으로 쓴다.
  collect_daily  수집 누락률 리포트 (원본 버킷 reports/missing_rate/, 여러 줄 JSON)   — B
  pipeline_run   Silver·ML-ready 실행과 계약 검사 기록 (원본 버킷 silver2/_runs/)    — C
  agent_daily    에이전트 활동 (CloudWatch /tms/app/agent, 14일 보관)                 — D
  cost_daily     서비스별 비용, 크레딧 빼기 전 (비용 탐색기)                         — A
  sfn_run        상태 머신 실행 (추론·Silver·RDS 적재, 실행 기록 90일 보관)           — A
  smoke_live_daily · smoke_event · smoke_viewers_5m  연기 라이브 (기록 버킷 + IVS 지표)  — B (R16)
쓰는 곳: s3://<OPS_BUCKET>/ops/<종류>/dt=YYYY-MM-DD/part.jsonl (같은 날짜를 다시 돌리면 덮어씀, 멱등).
원본 버킷은 읽기만 한다(원칙 I). 한 종류가 실패해도 나머지는 진행하고, 끝에 실패가 있으면 예외를 던져 알람을 울린다.

입력: {} (KST 어제) · {"date": "YYYY-MM-DD"} · {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"} (지난 날짜 다시 만들기)
외부 패키지 없음(표준 라이브러리 + boto3).
"""
from __future__ import annotations

import json
import os
import time
from datetime import UTC, date, datetime, timedelta, timezone

import smoke_live
import summarize

KST = timezone(timedelta(hours=9))
KINDS = ("collect_daily", "pipeline_run", "agent_daily", "cost_daily", "sfn_run",
         "smoke_live_daily", "smoke_event", "smoke_viewers_5m")
SMOKE_KINDS = KINDS[5:]  # 원천을 한 번 읽어 세 표를 함께 만든다
MAX_DAYS = 62  # 한 번에 다시 만들 수 있는 최대 일수 (실수로 큰 범위를 넣지 않게)


def target_days(event: dict | None, now: datetime | None = None) -> list[date]:
    """입력 → 처리할 KST 날짜 목록 (오래된 날부터)."""
    event = event or {}
    if "date" in event:
        return [date.fromisoformat(event["date"])]
    if "from" in event or "to" in event:
        start, end = date.fromisoformat(event["from"]), date.fromisoformat(event["to"])
        if end < start:
            raise ValueError(f"to({end})가 from({start})보다 앞이다")
        n = (end - start).days + 1
        if n > MAX_DAYS:
            raise ValueError(f"한 번에 {MAX_DAYS}일까지만 다시 만든다: {n}일")
        return [start + timedelta(days=i) for i in range(n)]
    today = (now or datetime.now(UTC)).astimezone(KST).date()
    return [today - timedelta(days=1)]


def ops_key(kind: str, day: date) -> str:
    return f"ops/{kind}/dt={day.isoformat()}/part.jsonl"


def to_jsonl(rows: list[dict]) -> bytes:
    """행 목록 → 한 줄에 객체 하나 (Athena JSON SerDe가 읽는 모양). 행이 없으면 빈 파일."""
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows).encode("utf-8")


def collect_one(kind: str, day: date, clients: dict, env: dict, cache: dict | None = None) -> list[dict]:
    if kind in SMOKE_KINDS:
        cache = {} if cache is None else cache
        if day not in cache:
            cache[day] = smoke_live.collect(clients["s3"], clients.get("cw"), clients.get("ssm"),
                                            env["LIVE_BUCKET"], env["SMOKE_CAMERAS_PARAM"], day)
        return cache[day][kind]
    if kind == "collect_daily":
        return summarize.collect_daily(clients["s3"], env["RAW_BUCKET"], day)
    if kind == "pipeline_run":
        return summarize.pipeline_runs(clients["s3"], env["RAW_BUCKET"], day)
    if kind == "agent_daily":
        return summarize.agent_daily(clients["logs"], env["AGENT_LOG_GROUP"], day)
    if kind == "cost_daily":
        return summarize.cost_daily(clients["ce"], day)
    if kind == "sfn_run":
        return summarize.sfn_runs(clients["sfn"], env["STATE_MACHINE_ARNS"].split(","), day)
    raise ValueError(f"모르는 종류: {kind}")


def run(event: dict | None, clients: dict, env: dict, now: datetime | None = None) -> dict:
    """날짜마다 종류별로 요약해 쓴다. 결과 요약(종류별 행 수·키·실패)을 돌려준다."""
    out = {"days": [], "failures": []}
    cache: dict = {}
    for day in target_days(event, now):
        done = {}
        for kind in KINDS:
            t0 = time.monotonic()
            try:
                rows = collect_one(kind, day, clients, env, cache)
                key = ops_key(kind, day)
                clients["s3"].put_object(Bucket=env["OPS_BUCKET"], Key=key, Body=to_jsonl(rows),
                                         ContentType="application/x-ndjson")
                done[kind] = {"rows": len(rows), "key": key, "ms": round((time.monotonic() - t0) * 1000)}
            except Exception as e:  # noqa: BLE001 - 한 종류가 실패해도 나머지는 진행한다
                out["failures"].append({"day": day.isoformat(), "kind": kind, "error": f"{type(e).__name__}: {e}"})
        out["days"].append({"day": day.isoformat(), **done})
    return out


def handler(event, context=None):
    import boto3

    clients = {"s3": boto3.client("s3"), "logs": boto3.client("logs"),
               "ce": boto3.client("ce", region_name="us-east-1"),  # 비용 탐색기 API는 us-east-1
               "sfn": boto3.client("stepfunctions"), "cw": boto3.client("cloudwatch"), "ssm": boto3.client("ssm")}
    env = {k: os.environ[k] for k in ("RAW_BUCKET", "OPS_BUCKET", "AGENT_LOG_GROUP", "STATE_MACHINE_ARNS",
                                      "LIVE_BUCKET", "SMOKE_CAMERAS_PARAM")}
    t0 = time.monotonic()
    out = run(event, clients, env)
    print(json.dumps({"event": "ops_collect", **out, "ms": round((time.monotonic() - t0) * 1000)}, ensure_ascii=False))
    if out["failures"]:
        raise RuntimeError(f"요약 실패 {len(out['failures'])}건: {out['failures'][:3]}")
    return out
