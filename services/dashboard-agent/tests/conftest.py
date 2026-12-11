"""도구 시험용 임시 DB (실제 값은 쓰지 않는다: 합성 관측).

PostgreSQL 16 + pgvector가 필요하다. TEST_PG_PASSWORD가 없으면 DB 시험은 건너뛴다.
    TEST_PG_HOST(기본 localhost) TEST_PG_PORT(기본 55432) TEST_PG_USER(postgres) TEST_PG_PASSWORD
    로컬: docker run -d --name tms-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
시험마다 임시 데이터베이스를 만들고 끝나면 지운다. 스키마는 dashboard-load/migrations/의 모든 번호 파일을 그대로 적용한다.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("DOCS_SEARCH_ENABLED", "0")  # 시험은 지식 기반도 부르지 않는다
os.environ.setdefault("GUARDRAIL_ENABLED", "0")  # 시험은 AWS를 부르지 않는다(자동 켜짐이 자격 조회로 느려지지 않게)
os.environ.setdefault("LAW_CHECK", "0")  # 법령 부분 확인은 한 번 더 부르는 모델 호출이라 시험은 켜는 곳에서만 켠다

MIGRATIONS = Path(__file__).resolve().parents[2] / "dashboard-load" / "migrations"
SLOT = timedelta(minutes=30)
AS_OF = datetime(2026, 11, 12, 11, 30)  # 합성 자료의 마지막 칸
NOW = datetime(2026, 11, 12, 11, 40)  # 시험의 '지금'(자료가 10분 늦다)
FIRST = datetime(2026, 11, 10, 0, 0)

# 사업장(합성 이름) — id, 이름, 시도, 시군구
SITES = [
    ("S1", "가나에너지(주)", "경기도", "화성시"),
    ("S2", "다라화학㈜", "충청북도", "청주시"),
    ("S3", "마바제철 주식회사", "울산광역시", "남구"),
    ("S4", "사아정유", "경기도", "평택시"),  # 관측이 하나도 없는 사업장
    ("S5", "가나화학㈜", "경기도", "안산시"),  # 굴뚝이 없는 사업장(이름이 '가나'로 시작해 모호함을 시험한다)
]
# 굴뚝: (사업장, 굴뚝 번호)
STACKS = [("S1", "1"), ("S1", "2"), ("S2", "1"), ("S3", "1"), ("S4", "1")]


def _params():
    pw = os.environ.get("TEST_PG_PASSWORD")
    if not pw:
        return None
    return {
        "host": os.environ.get("TEST_PG_HOST", "localhost"),
        "port": int(os.environ.get("TEST_PG_PORT", "55432")),
        "user": os.environ.get("TEST_PG_USER", "postgres"),
        "password": pw,
    }


def stack_key(site: str, code: str) -> str:
    return f"{site}지역|{site}사업장|{code}"


def _value(site: str, code: str, item: str, t: datetime) -> tuple[float | None, float, int]:
    """(값, 허용기준, 상태 코드). 시험이 기대값을 직접 계산할 수 있게 규칙을 단순하게 둔다."""
    limit = 50.0 if item == "nox" else 100.0
    day = t.date().isoformat()  # 칸의 시각이 하루를 가른다(obs_date = measured_at::date)
    hhmm = t.strftime("%H:%M")
    if (site, code) == ("S1", "1"):
        if item == "sox":
            return 5.0, limit, 0
        if day == "2026-11-11":
            if hhmm in ("12:30", "13:00"):
                return (60.0 if hhmm == "12:30" else 55.0), limit, 0  # 초과 2칸(120%, 110%)
            if hhmm in ("02:30", "03:00", "03:30"):  # 기기점검 3칸
                return None, limit, 5
            if hhmm in ("04:30", "05:00"):  # 행 없음(수신 기록 없음) 2칸
                return None, limit, -1
        return 20.0, limit, 0
    if (site, code) == ("S1", "2"):
        return (46.0 if item == "nox" else 5.0), limit, 0  # 92% — 근접(≥90, <100)
    if (site, code) == ("S2", "1"):
        if day == "2026-11-11":
            return None, limit, 3  # 하루 종일 미수신
        return 30.0, limit, 0
    if (site, code) == ("S3", "1"):
        if item == "nox" and day == "2026-11-10" and hhmm == "12:00":
            return 150.0, limit, 0  # 극단값(기준의 300%): 측정 이상일 수 있다
        return (10.0 if item == "nox" else 1.0), limit, 0
    return None, limit, -1  # S4: 관측 없음


@pytest.fixture(scope="session")
def pgdb():
    params = _params()
    if params is None:
        pytest.skip("TEST_PG_PASSWORD가 없어 DB 시험을 건너뜁니다")
    import psycopg
    from psycopg.rows import dict_row

    from app.tools.core import PsycopgDb

    name = f"tms_tools_{uuid.uuid4().hex[:8]}"
    admin = psycopg.connect(dbname="postgres", autocommit=True, **params)
    admin.execute(f'CREATE DATABASE "{name}"')
    conn = psycopg.connect(dbname=name, autocommit=True, row_factory=dict_row, **params)
    try:
        for f in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):  # 001~ 전부: A의 0xx + D 대역 3xx(301 대화 상태·302 보고 뷰, spec 323)
            conn.execute(f.read_text(encoding="utf-8"))
        for sid, display, sido, sigungu in SITES:
            conn.execute(
                "INSERT INTO ref.site (site_id, display_name, region_sido, region_sigungu, source_version) VALUES (%s,%s,%s,%s,'test')",
                (sid, display, sido, sigungu),
            )
            conn.execute(
                "INSERT INTO ref.site_name_map (area_nm, fact_manage_nm, valid_from, site_id, confirmed_by) VALUES (%s,%s,'2020-01-01',%s,'auto')",
                (f"{sid}지역", f"{sid}사업장", sid),
            )
        rows = []
        for sid, code in STACKS:
            conn.execute(
                "INSERT INTO ref.stack (stack_key, area_nm, fact_manage_nm, stack_code, source) VALUES (%s,%s,%s,%s,'site_list')",
                (stack_key(sid, code), f"{sid}지역", f"{sid}사업장", code),
            )
            t = FIRST
            while t <= AS_OF:
                for item in ("nox", "sox"):
                    v, limit, status = _value(sid, code, item, t)
                    if status == -1:
                        continue
                    ratio = None if v is None else round(v / limit * 100, 6)
                    rows.append((stack_key(sid, code), item, t, v, limit if v is not None else None, ratio, status, "recent"))
                t += SLOT
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO obs.measurement_30m (stack_key, item, measured_at, value, limit_value, ratio_pct, status_code, load_path, loaded_at)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())",
                rows,
            )
        yield PsycopgDb(conn)
    finally:
        conn.close()
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    """호출 상한(app/ratelimit.py)은 test_ratelimit.py에서만 켠다. 다른 시험은 같은 사용자로 여러 번 묻는다."""
    from app import ratelimit

    monkeypatch.setenv("AGENT_RATE_PER_MIN", "0")
    monkeypatch.setenv("AGENT_COOLDOWN_SEC", "0")  # 욕설·같은 질문 반복 잠깐 멈춤(12-07)도 test_ratelimit.py에서만
    # 운영 기본은 오케스트레이션(spec 326)이다. 단일 경로의 단계·응답 순서를 확인하는 기존 시험은 AGENT_ORCH=0으로 돈다.
    # 오케스트레이션은 test_orch.py가 켜고, 불변 조건은 AGENT_ORCH=1 INV_SEEDS=…로 켜고 돌린다.
    if os.environ.get("AGENT_ORCH") != "1" or not os.environ.get("INV_SEEDS"):
        monkeypatch.setenv("AGENT_ORCH", "0")
    monkeypatch.setenv("AGENT_RATE_PER_DAY", "0")
    # 운영 기본은 하나짜리 Agent(12-06). 오케스트레이션 시험 대부분은 분야를 나누는 경로(Agent 이름 data·law…)를 보므로 시험에서는 기본으로 나눈다.
    # 하나짜리 경로는 test_single_agent.py가 AGENT_SPLIT=0으로 켠다.
    monkeypatch.setenv("AGENT_SPLIT", "1")
    ratelimit.reset()
    yield
    ratelimit.reset()
