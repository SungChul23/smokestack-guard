"""사람이 실행하는 명령 (spec 012, contracts §4). AWS·DB 명령은 사람이 실행한다(AGENTS.md).

    python run_dashboard_load.py migrate [--dry-run]
    python run_dashboard_load.py load-ref --sites s3://…/ref/sites/<버전>.csv [--dry-run]
    python run_dashboard_load.py backfill --from 2026-10-30 --to 2026-11-19 [--dry-run]
    python run_dashboard_load.py status
    python run_dashboard_load.py ops-reader-password [--dry-run]   # 팀 운영 현황판(020) 읽기 계정 비밀번호 설정·교체

migrate · load-ref · status는 베스천 터널(기본 localhost:5433)로 tms_admin이 접속한다.
    ssh -i tms-bastion.pem -L 5433:<db_host>:5432 ec2-user@bastion.smokestack-guard.store
관리자 비밀번호는 실행할 때 Secrets Manager에서 읽고, 출력하거나 저장하지 않는다.
backfill은 상태 머신을 날짜마다 실행한다(본인 IAM 권한).
"""
from __future__ import annotations

import argparse
import io
import json
import secrets
import string
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import boto3
import pandas as pd

import db

REGION = "ap-northeast-2"
ACCOUNT = "952900391026"
STATE_MACHINE = f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:tms-dashboard-load"
SECRET_ARN_PARAM = "/tms/app/config/db-secret-arn"
MIGRATIONS = Path(__file__).resolve().parent / "migrations"
OPS_READER = "tms_ops_reader"
OPS_READER_SECRET = "tms/ops-dashboard/db-reader"  # tms-ops-dashboard 스택이 껍데기만 만든다 (spec 020 research R3)


def admin_connection(host: str, port: int):
    ssm = boto3.client("ssm", region_name=REGION)
    arn = ssm.get_parameter(Name=SECRET_ARN_PARAM)["Parameter"]["Value"]
    secret = json.loads(boto3.client("secretsmanager", region_name=REGION).get_secret_value(SecretId=arn)["SecretString"])
    return db.connect(host, port, secret["username"], password=secret["password"],
                      tls=db.ssl_context(verify_hostname=False))


def read_sites(path: str) -> pd.DataFrame:
    if path.startswith("s3://"):
        bucket, key = path[5:].split("/", 1)
        body = boto3.client("s3", region_name=REGION).get_object(Bucket=bucket, Key=key)["Body"].read()
        return pd.read_csv(io.BytesIO(body), dtype=str)
    return pd.read_csv(path, dtype=str)


def cmd_migrate(args) -> None:
    conn = admin_connection(args.host, args.port)
    try:
        files = db.migrate(conn, MIGRATIONS, dry_run=args.dry_run)
    finally:
        conn.close()
    print(("적용할 파일: " if args.dry_run else "적용함: ") + (", ".join(files) or "없음"))


def cmd_load_ref(args) -> None:
    df = read_sites(args.sites)
    sites, names, shared = db.validate_sites(df)
    version = Path(args.sites).stem
    print(f"사업장 {len(sites)} · 자동 연결할 이름 {len(names)} · 좌표 없음 {int(sites['lat'].isna().sum())} (버전 {version})")
    if not shared.empty:
        print(f"동명 사업장 {len(shared)}곳은 자동 연결하지 않음 (사람이 site_name_map에 넣는다): "
              + ", ".join(shared["site_id"]))
    if args.dry_run:
        return
    conn = admin_connection(args.host, args.port)
    try:
        print(db.load_ref(conn, df, version))
    finally:
        conn.close()


def _dates(a: date, b: date) -> list[date]:
    return [a + timedelta(days=n) for n in range((b - a).days + 1)]


def cmd_backfill(args) -> None:
    days = _dates(date.fromisoformat(args.date_from), date.fromisoformat(args.date_to))
    if args.dry_run:
        print(f"{len(days)}일: {days[0]} ~ {days[-1]}")
        return
    sfn = boto3.client("stepfunctions", region_name=REGION)
    failed = []
    print("date        status     read   upserted  unchanged")
    for d in days:
        arn = sfn.start_execution(stateMachineArn=STATE_MACHINE,
                                  input=json.dumps({"mode": "day", "date": d.isoformat()}))["executionArn"]
        while (res := sfn.describe_execution(executionArn=arn))["status"] == "RUNNING":
            time.sleep(5)
        out = json.loads(res.get("output") or "{}")
        rows = out.get("load", {}).get("Payload", {}).get("rows", {})
        status = res["status"] if "skipped" not in out else f"skip:{out['skipped']}"
        print(f"{d}  {status:<9} {rows.get('read', '-'):>6} {rows.get('upserted', '-'):>9} {rows.get('unchanged', '-'):>10}")
        if res["status"] != "SUCCEEDED":
            failed.append(d)
    if failed:
        print("실패한 날짜: " + ", ".join(map(str, failed)))
        print(f"다시: python run_dashboard_load.py backfill --from {failed[0]} --to {failed[-1]}")
        sys.exit(1)


def cmd_status(args) -> None:
    conn = admin_connection(args.host, args.port)
    try:
        for r in conn.run("SELECT run_id, result, rows_read, rows_upserted, rows_unchanged, summary_days "
                          "FROM ops.load_run ORDER BY started_at DESC LIMIT 10"):
            print(*r)
        n = conn.run("SELECT count(*), count(site_id) FROM ref.v_stack")[0]
        print(f"--- 굴뚝 {n[0]} 중 사업장 연결 {n[1]}")
        print("--- 날짜별 관측 행 수 (최근 14일)")
        for r in conn.run("SELECT measured_at::date, item, count(*) FROM obs.measurement_30m "
                          "WHERE measured_at >= now()::date - 14 GROUP BY 1, 2 ORDER BY 1, 2"):
            print(*r)
    finally:
        conn.close()


def new_password(n: int = 32) -> str:
    """영문·숫자만 (SQL 문자열 안에 그대로 넣어도 깨지지 않게)."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def set_ops_reader_password(conn, sm, password: str) -> str:
    """DB 계정과 Secrets Manager 비밀에 같은 비밀번호를 넣는다. 비밀 버전 ID만 돌려준다(값은 돌려주지 않음).

    DB를 먼저 바꾸고 비밀을 넣는다. 비밀 넣기가 실패하면 다시 실행하면 된다(새 비밀번호로 둘 다 다시 맞춤).
    """
    if not password.isalnum():
        raise ValueError("비밀번호는 영문·숫자만")
    if not conn.run("SELECT 1 FROM pg_roles WHERE rolname = :r", r=OPS_READER):
        raise RuntimeError(f"{OPS_READER} 계정이 없다. migrate(011)를 먼저 한다")
    conn.run(f"ALTER ROLE {OPS_READER} PASSWORD '{password}'")  # 영문·숫자만이라 따옴표가 깨지지 않는다
    resp = sm.put_secret_value(SecretId=OPS_READER_SECRET,
                               SecretString=json.dumps({"username": OPS_READER, "password": password}))
    return resp["VersionId"]


def cmd_ops_reader_password(args) -> None:
    """팀 운영 현황판(020): tms_ops_reader 비밀번호를 새로 만들어 DB와 비밀에 넣는다. 값은 출력하지 않는다."""
    sm = boto3.client("secretsmanager", region_name=REGION)
    sm.describe_secret(SecretId=OPS_READER_SECRET)  # 비밀 껍데기가 없으면 여기서 멈춘다(tms-ops-dashboard apply 먼저)
    if args.dry_run:
        print(f"[dry-run] {OPS_READER} 비밀번호를 새로 만들어 DB와 비밀 {OPS_READER_SECRET}에 넣는다 (값은 출력하지 않음)")
        return
    conn = admin_connection(args.host, args.port)
    try:
        version = set_ops_reader_password(conn, sm, new_password())
    finally:
        conn.close()
    print(f"완료: {OPS_READER} 비밀번호를 DB와 비밀 {OPS_READER_SECRET}(버전 {version})에 넣었다. 값은 출력하지 않는다.")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="localhost", help="베스천 터널 주소")
    p.add_argument("--port", type=int, default=5433)
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate"); m.add_argument("--dry-run", action="store_true")
    r = sub.add_parser("load-ref"); r.add_argument("--sites", required=True); r.add_argument("--dry-run", action="store_true")
    b = sub.add_parser("backfill")
    b.add_argument("--from", dest="date_from", required=True); b.add_argument("--to", dest="date_to", required=True)
    b.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    o = sub.add_parser("ops-reader-password"); o.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    {"migrate": cmd_migrate, "load-ref": cmd_load_ref, "backfill": cmd_backfill, "status": cmd_status,
     "ops-reader-password": cmd_ops_reader_password}[args.cmd](args)


if __name__ == "__main__":
    main()
