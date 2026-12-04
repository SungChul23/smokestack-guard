"""연결 풀(2026-12-04): 요청이 끝나면 연결을 돌려주고, 커밋하지 않은 쓰기는 남기지 않는다."""

from __future__ import annotations

import os

import pytest

from app import db as dbmod

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_PG_PASSWORD"), reason="TEST_PG_PASSWORD가 없으면 DB 시험은 건너뛴다"
)


@pytest.fixture()
def pool(monkeypatch):
    monkeypatch.setenv("DB_HOST", os.environ.get("TEST_PG_HOST", "localhost"))
    monkeypatch.setenv("DB_PORT", os.environ.get("TEST_PG_PORT", "55432"))
    monkeypatch.setenv("DB_USER", os.environ.get("TEST_PG_USER", "postgres"))
    monkeypatch.setenv("DB_NAME", "postgres")
    monkeypatch.setenv("DB_SSLMODE", "disable")
    monkeypatch.setenv("DB_POOL_MAX", "2")
    monkeypatch.setattr(dbmod, "_iam_token", lambda h, p, u: os.environ["TEST_PG_PASSWORD"])
    monkeypatch.setattr(dbmod, "_pool", None)
    p = dbmod._get_pool()
    p.wait()
    yield p
    p.close()
    monkeypatch.setattr(dbmod, "_pool", None)


def _request(fn, fail=False):
    g = dbmod.get_conn()
    conn = next(g)
    fn(conn)
    if fail:
        with pytest.raises(RuntimeError):
            g.throw(RuntimeError("라우트 오류"))
    else:
        with pytest.raises(StopIteration):
            next(g)


def test_connection_reused_and_returned(pool):
    pids = []
    for _ in range(5):
        _request(lambda c: pids.append(c.execute("SELECT pg_backend_pid()").fetchone()[0]))
    assert len(set(pids)) <= 2
    s = pool.get_stats()
    assert s["pool_size"] == s["pool_available"]  # 모두 돌아와 있다


def test_uncommitted_and_failed_writes_do_not_stay(pool):
    _request(
        lambda c: (
            c.execute("DROP TABLE IF EXISTS api_pool_probe"),
            c.execute("CREATE TABLE api_pool_probe (x int)"),
            c.commit(),
        )
    )
    _request(lambda c: c.execute("INSERT INTO api_pool_probe VALUES (1)"))  # 커밋 안 함
    _request(lambda c: c.execute("INSERT INTO api_pool_probe VALUES (2)"), fail=True)  # 오류
    _request(lambda c: (c.execute("INSERT INTO api_pool_probe VALUES (3)"), c.commit()))  # 커밋함
    got = []
    _request(
        lambda c: got.append(c.execute("SELECT array_agg(x) FROM api_pool_probe").fetchone()[0])
    )
    assert got == [[3]]
    _request(lambda c: (c.execute("DROP TABLE api_pool_probe"), c.commit()))
