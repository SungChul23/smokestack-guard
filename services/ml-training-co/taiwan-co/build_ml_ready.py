"""Issue #115 승인 후 실행하는 대만 Silver CO 전용 ML-ready 생성기."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import numpy as np
import pandas as pd

from tms_co.config import (ATHENA_DATABASE, ATHENA_WORKGROUP, EMBARGO_MINUTES, ML_READY_MANIFEST,
                           ML_READY_ROOT, REGION, TAIWAN_PERIOD, TAIWAN_SILVER, TAIWAN_TIMEZONE)
from tms_co.dataset import prepare_frame, times
from tms_co.silver_transform import to_ml_ready

SILVER_COLUMNS = ("stack_code", "item", "unit", "status", "ts_local", "ts_kst", "value", "limit", "ratio")


def read_silver(destination):
    import boto3
    import time

    athena = boto3.client("athena", region_name=REGION)
    s3 = boto3.client("s3", region_name=REGION)
    start, end = TAIWAN_PERIOD
    cols = ", ".join(f'"{c}"' for c in SILVER_COLUMNS)
    sql = (f'SELECT {cols} FROM "{ATHENA_DATABASE}"."{TAIWAN_SILVER}" '
           f"WHERE item = 'co' AND year IN ('2023','2024','2025','2026') "
           f"AND ts_local >= TIMESTAMP '{start} 00:00:00' AND ts_local < TIMESTAMP '{end} 00:00:00'")
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=ATHENA_WORKGROUP,
            QueryExecutionContext={"Database": ATHENA_DATABASE, "Catalog": "AwsDataCatalog"})["QueryExecutionId"]
    print(f"Athena CO query {qid}", flush=True)
    while True:
        result = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = result["Status"]["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            raise RuntimeError(result["Status"].get("StateChangeReason", state))
        time.sleep(2)
    remote = urlsplit(result["ResultConfiguration"]["OutputLocation"])
    if remote.scheme != "s3":
        raise ValueError("Athena S3 결과 경로가 필요합니다")
    s3.download_file(remote.netloc, remote.path.lstrip("/"), str(destination))
    return {"database": ATHENA_DATABASE, "table": TAIWAN_SILVER, "workgroup": ATHENA_WORKGROUP,
            "query_execution_id": qid, "data_scanned_bytes": result["Statistics"]["DataScannedInBytes"]}


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(frame, directory, provenance):
    if frame.empty or not frame.item.eq("co").fillna(False).all():
        raise ValueError("대만 Silver CO 행이 비었거나 다른 물질이 포함됐습니다")
    status = frame.status.eq("ok").fillna(False)
    unit = frame.unit.eq("ppm").fillna(False)
    candidate = frame.loc[status & unit, list(SILVER_COLUMNS)].copy()
    if candidate.empty:
        raise ValueError("대만 Silver에 정상 ppm CO 관측이 없습니다")
    clock = times(candidate.ts_local, TAIWAN_TIMEZONE)
    lo, hi = [pd.Timestamp(t, tz=TAIWAN_TIMEZONE) for t in TAIWAN_PERIOD]
    if not clock.between(lo, hi, inclusive="left").all():
        raise ValueError("대만 CO 관측이 지정 기간을 벗어났습니다")
    candidate["ts_local"] = clock.dt.tz_localize(None)
    if (candidate.stack_code.isna().any() or candidate.stack_code.eq("").any()
        or candidate.duplicated(["stack_code", "item", "ts_local"]).any()):
        raise ValueError("대만 CO 굴뚝 키 누락·중복")
    nums = candidate[["value", "limit", "ratio"]].apply(pd.to_numeric, errors="raise").to_numpy(float)
    if (not np.isfinite(nums).all() or (nums[:, 1] <= 0).any()
        or not np.allclose(nums[:, 0] / nums[:, 1], nums[:, 2], rtol=1e-9, atol=1e-10)):
        raise ValueError("정상 ppm CO 행의 측정값·기준치·저장 비율 계약 오류")

    records, audit, counts = [], {"C6-C": {}, "C6-R": {}}, {"positive": 0, "negative": 0}
    written_rows = 0
    starts = {"C6-C": [], "C6-R": []}
    ends = {"C6-C": [], "C6-R": []}
    # 같은 굴뚝의 전체 기간을 하나의 shard에 둬 월 경계를 이어서 계산한다.
    codes, names = pd.factorize(candidate.stack_code, sort=True)
    grouped = candidate.assign(shard=codes // 16).groupby("shard", sort=True)
    for i, group in grouped:
        ready = to_ml_ready(group.drop(columns="shard"), "tw_cems")
        if len(ready) != len(group):
            raise ValueError("CO 관측 행 보존 실패")
        for mid in audit:
            ds, stats = prepare_frame(ready, mid, periods={"train": TAIWAN_PERIOD},
                                      source="tw_cems", timezone=TAIWAN_TIMEZONE)
            rows = ds["train"]["rows"]
            for key, number in stats["train"].items():
                audit[mid][key] = audit[mid].get(key, 0) + number
            if len(rows):
                starts[mid].append(rows.measured_at.min())
                ends[mid].append(rows.measured_at.max())
            if mid == "C6-C":
                y = ds["train"]["y"]
                counts["positive"] += int(y.eq(1).sum())
                counts["negative"] += int(y.eq(0).sum())
        path = directory / f"part-{i:04d}.parquet"
        ready.to_parquet(path, index=False)
        records.append({"name": path.name, "rows": len(ready), "sha256": file_hash(path)})
        written_rows += len(ready)
    if not all(counts.values()) or not audit["C6-R"].get("complete_rows"):
        raise ValueError("C6-C 두 클래스 또는 C6-R 회귀 적격 행이 없습니다")
    for mid, stat in audit.items():
        stat.update(eligible_rows=stat["complete_rows"] + stat["partial_rows"],
                    first_eligible= min(starts[mid]).isoformat(), last_eligible=max(ends[mid]).isoformat())
    audit["C6-C"].update(**counts, positive_rate=counts["positive"]/sum(counts.values()))
    manifest = {
        "format_version": 1, "source": "tw_cems", "pollutant": "co", "timezone": TAIWAN_TIMEZONE,
        "period_end_exclusive": list(TAIWAN_PERIOD), "embargo_minutes": EMBARGO_MINUTES,
        "source_provenance": provenance, "source_rows": len(frame), "unique_stacks": len(names),
        "ml_ready_rows": written_rows, "excluded_non_ok_status": int((~status).sum()),
        "source_status_counts": {str(k): int(v) for k, v in frame.status.value_counts(dropna=False).items()},
        "excluded_ok_non_ppm": int((status & ~unit).sum()),
        "excluded_end_embargo_rows": int((clock >= hi-pd.Timedelta(minutes=EMBARGO_MINUTES)).sum()),
        "observed_start": clock.min().isoformat(), "observed_end": clock.max().isoformat(),
        "model_audit": audit, "files": records,
    }
    (directory / ML_READY_MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def publish(directory, uri, manifest):
    import boto3

    u = urlsplit(uri)
    client = boto3.client("s3", region_name=REGION)
    for filename in [*(r["name"] for r in manifest["files"]), ML_READY_MANIFEST]:
        with (directory / filename).open("rb") as stream:
            client.put_object(Bucket=u.netloc, Key=f"{u.path.strip('/')}/{filename}",
                              Body=stream, IfNoneMatch="*")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--output-s3-uri")
    parser.add_argument("--local-silver", type=Path, help="테스트·재현용 CO Silver CSV")
    args = parser.parse_args()
    uri = args.output_s3_uri.rstrip("/") if args.output_s3_uri else None
    if uri and not re.fullmatch(re.escape(ML_READY_ROOT) + r"/[A-Za-z0-9][A-Za-z0-9_-]{0,63}", uri):
        parser.error(f"S3 출력은 {ML_READY_ROOT}/<실행 ID>여야 합니다")
    if uri and args.local_silver:
        parser.error("로컬 테스트 입력을 운영 S3 경로에 게시할 수 없습니다")
    if args.output_dir.exists():
        parser.error("기존 로컬 결과 경로는 사용할 수 없습니다")
    args.output_dir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="tw-co-", dir=args.output_dir.parent.resolve()) as temporary:
        source = args.local_silver or Path(temporary) / "silver.csv"
        provenance = {"local_path": str(source.resolve())} if args.local_silver else read_silver(source)
        frame = pd.read_csv(source, usecols=SILVER_COLUMNS, dtype={"stack_code": str})
        staging = Path(temporary) / "dataset"
        staging.mkdir()
        manifest = build(frame, staging, provenance)
        # 새 디렉터리 생성으로 기존 로컬 결과를 보호하고, 검증된 Parquet와 manifest만 남긴다.
        args.output_dir.mkdir(exist_ok=False)
        for file in staging.iterdir():
            os.rename(file, args.output_dir / file.name)
        if uri:
            publish(args.output_dir, uri, manifest)
        print(json.dumps({"directory": str(args.output_dir), "s3_uri": uri, "model_audit": manifest["model_audit"]},
                         ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

