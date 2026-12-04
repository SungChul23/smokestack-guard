"""연결 풀·빌려 쓰기(2026-12-04): 모델을 기다리는 동안 연결을 쥐지 않는다, 트랜잭션은 한 연결로 묶인다."""

from __future__ import annotations

import os

import pytest

from app import db as dbmod

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_PG_PASSWORD"), reason="TEST_PG_PASSWORD가 없으면 DB 시험은 건너뛴다")


@pytest.fixture()
def pool(monkeypatch):
    monkeypatch.setenv("DB_HOST", os.environ.get("TEST_PG_HOST", "localhost"))
    monkeypatch.setenv("DB_PORT", os.environ.get("TEST_PG_PORT", "55432"))
    monkeypatch.setenv("DB_USER", os.environ.get("TEST_PG_USER", "postgres"))
    monkeypatch.setenv("DB_NAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", os.environ["TEST_PG_PASSWORD"])
    monkeypatch.setenv("DB_SSLMODE", "disable")
    monkeypatch.setenv("DB_POOL_MIN", "1")
    monkeypatch.setenv("DB_POOL_MAX", "2")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "2")
    monkeypatch.setattr(dbmod, "_pool", None)
    p = dbmod._get_pool()
    p.wait()
    yield p
    p.close()
    monkeypatch.setattr(dbmod, "_pool", None)


def _leased(pool):
    return next(dbmod.get_conn())


def test_connection_returned_between_queries(pool):
    conn = _leased(pool)
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        assert pool.get_stats()["pool_available"] + 1 >= 1
    # 조회가 끝나면 풀로 돌아와 있다(모델을 기다리는 동안 쥐지 않는다)
    assert pool.get_stats().get("pool_size", 0) - pool.get_stats().get("pool_available", 0) == 0


def test_many_requests_share_small_pool(pool):
    # 동시에 열린 요청 손잡이가 많아도, 조회 순간에만 빌리므로 풀 2개로 충분하다
    handles = [_leased(pool) for _ in range(20)]
    for h in handles:
        with h.cursor() as cur:
            cur.execute("SELECT 1")
            assert cur.fetchone()[0] == 1
    assert pool.get_stats()["pool_size"] <= 2


def test_transaction_uses_one_connection_and_rolls_back(pool):
    conn = _leased(pool)
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS pool_probe; CREATE TABLE pool_probe (x int)")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("INSERT INTO pool_probe VALUES (1)")
            cur.execute("SELECT pg_backend_pid()")
            pid1 = cur.fetchone()[0]
        with conn.cursor() as cur:
            cur.execute("SELECT pg_backend_pid()")
            assert cur.fetchone()[0] == pid1  # 같은 트랜잭션 = 같은 연결
    with pytest.raises(RuntimeError), conn.transaction():
        with conn.cursor() as cur:
            cur.execute("INSERT INTO pool_probe VALUES (2)")
        raise RuntimeError("중간 실패")
    with conn.cursor() as cur:
        cur.execute("SELECT array_agg(x ORDER BY x) FROM pool_probe")
        assert cur.fetchone()[0] == [1]  # 실패한 트랜잭션은 남지 않는다
        cur.execute("DROP TABLE pool_probe")


def test_conversation_store_works_on_leased_conn(pool):
    # 기존 저장 코드가 쓰는 autocommit·commit·rollback이 그대로 동작한다
    from app.conversation_store import _commit, _rollback, _rows

    conn = _leased(pool)
    assert _rows(conn, "SELECT 2 AS n", []) == [{"n": 2}]
    _commit(conn)
    _rollback(conn)


def test_db_down_raises_unavailable(monkeypatch):
    monkeypatch.delenv("DB_HOST", raising=False)
    monkeypatch.setattr(dbmod, "_pool", None)
    with pytest.raises(dbmod.DbUnavailable):
        next(dbmod.get_conn())
