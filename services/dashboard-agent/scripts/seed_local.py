"""로컬 시험용: 보관해 둔 하루치 자료(D/dashboard-preview/.../local-ktms-*)를 로컬 PostgreSQL에 적재한다.

운영 적재(dashboard-load)를 대신하지 않는다. 화면에서 카드 도구를 눈으로 확인하려는 용도이며, 운영 값이 아닌 보관 자료만 쓴다.
  사용: python scripts/seed_local.py [--days 5]
  환경: TEST_PG_HOST(localhost) TEST_PG_PORT(55432) TEST_PG_USER(postgres) TEST_PG_PASSWORD(필수) · SEED_DB(기본 tms_local)
데이터베이스를 지우고 다시 만든다. 스키마는 dashboard-load/migrations/001~006 그대로다. 항목은 DB 제약대로 NOx·SOx만 넣는다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "D" / "dashboard-preview" / "regional-console" / "assets" / "local-ktms-20261112"
MIGRATIONS = ROOT / "services" / "dashboard-load" / "migrations"

STATUS = {  # 원본 상태 글 → ref.status_code
    "측정자료확인중(가동중지)": 1, "측정자료확인중": 2, "미수신": 3, "보수중": 4, "기기점검": 5,
}
ITEM_INDEX = {"nox": 0, "sox": 1}  # observations[i][1][항목 순서]


def parse_value(raw: list) -> tuple[float | None, float | None, int]:
    """[값 또는 상태 글, 허용기준] → (값, 기준, 상태 코드). 값도 상태도 없으면 미측정(8)."""
    v, lim = raw[0], raw[1]
    limit = float(lim) if lim not in (None, "") else None
    if v is None:
        return None, limit, 8
    try:
        return float(str(v).replace(",", "")), limit, 0  # 원본에 "1,911.71"처럼 쉼표가 붙은 값이 있다
    except ValueError:
        return None, limit, STATUS.get(str(v).strip(), 99)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5)
    days = ap.parse_args().days
    pw = os.environ.get("TEST_PG_PASSWORD")
    if not pw:
        sys.exit("TEST_PG_PASSWORD가 필요합니다.")
    params = {"host": os.environ.get("TEST_PG_HOST", "localhost"), "port": int(os.environ.get("TEST_PG_PORT", "55432")), "user": os.environ.get("TEST_PG_USER", "postgres"), "password": pw}
    name = os.environ.get("SEED_DB", "tms_local")

    admin = psycopg.connect(dbname="postgres", autocommit=True, **params)
    admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.execute(f'CREATE DATABASE "{name}"')
    conn = psycopg.connect(dbname=name, autocommit=True, **params)
    for f in sorted(MIGRATIONS.glob("00[1-6]_*.sql")):
        conn.execute(f.read_text(encoding="utf-8"))

    latest = json.loads((DATA / "latest.js").read_text(encoding="utf-8").split("=", 1)[1].rstrip().rstrip(";"))
    sites = {s["site_id"]: s for s in latest["sites"]}
    for sid, s in sites.items():
        sido = s.get("boundary_region") or ""
        parts = (s.get("address") or "").split()
        sigungu = parts[1] if len(parts) > 1 else ""
        conn.execute(
            "INSERT INTO ref.site (site_id, display_name, region_sido, region_sigungu, address, lat, lon, source_version) VALUES (%s,%s,%s,%s,%s,%s,%s,'local')",
            (sid, s["source_name"].strip(), sido, sigungu, s.get("address"), s.get("latitude"), s.get("longitude")),
        )
        conn.execute("INSERT INTO ref.site_name_map (area_nm, fact_manage_nm, valid_from, site_id, confirmed_by) VALUES (%s,%s,'2020-01-01',%s,'local')", (sid, sid, sid))

    # 1) 파일을 읽어 굴뚝·관측을 메모리에 모은다 (COPY가 열린 연결에서 다른 문장을 보내면 멈춘다)
    stacks: dict[str, tuple[str, str]] = {}
    rows: list[tuple] = []
    done: set[tuple[str, str]] = set()  # 날짜 파일 경계의 같은 칸이 두 번 들어오지 않게
    now = datetime.now().isoformat(sep=" ")
    for site_dir in sorted((DATA / "history").iterdir()):
        if site_dir.name not in sites:
            continue
        for f in sorted(site_dir.glob("*.json"))[-days:]:
            day = json.loads(f.read_text(encoding="utf-8"))
            for st in day["stacks"]:
                key = f"{site_dir.name}|{site_dir.name}|{st['stack_code']}"
                stacks.setdefault(key, (site_dir.name, st["stack_code"]))
                for obs in st["observations"]:
                    t = obs[0]
                    if (key, t) in done:
                        continue
                    done.add((key, t))
                    for item, idx in ITEM_INDEX.items():
                        value, limit, code = parse_value(obs[1][idx])
                        ratio = None if value is None or not limit else round(value / limit * 100, 4)
                        rows.append((key, item, t, value, limit if value is not None else None, ratio, code, "backfill", now))
    # 2) 굴뚝을 먼저 넣고
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO ref.stack (stack_key, area_nm, fact_manage_nm, stack_code, source) VALUES (%s,%s,%s,%s,'observed') ON CONFLICT DO NOTHING",
            [(k, sid, sid, code) for k, (sid, code) in stacks.items()],
        )
    # 3) 관측을 COPY로 넣는다
    with conn.cursor() as cur, cur.copy(
        "COPY obs.measurement_30m (stack_key, item, measured_at, value, limit_value, ratio_pct, status_code, load_path, loaded_at) FROM STDIN"
    ) as cp:
        for r in rows:
            cp.write_row(r)
    n_stack, n_rows = len(stacks), len(rows)
    conn.execute("ANALYZE obs.measurement_30m")
    print(f"적재 완료: 사업장 {len(sites)}곳, 굴뚝 {n_stack}개, 관측 {n_rows:,}건 ({name})")


if __name__ == "__main__":
    main()
