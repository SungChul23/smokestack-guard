"""RDS 연결 (읽기 도구·대화 기록용). dashboard-api/app/db.py와 같은 접속 규칙이다.

- 기본 계정 tms_app(IAM 인증): ref·obs 읽기, app 읽기·쓰기. 서버 역할에 rds-db:connect가 있어야 한다(A).
- 로컬·시험: DB_PASSWORD가 있으면 그 비밀번호로 접속한다(IAM 토큰을 만들지 않는다). DB_SSLMODE(기본 require)로 암호화를 끌 수 있다.
- 연결 풀(2026-12-04): 서버마다 연결을 DB_POOL_MIN~DB_POOL_MAX개(기본 1~5) 다시 쓴다. IAM 토큰은 새 연결을 만들 때만 받는다.
- 빌려 쓰기: 요청은 연결을 처음부터 끝까지 쥐지 않는다. 조회 한 번·트랜잭션 하나 동안만 풀에서 빌리고 바로 돌려준다.
  그래서 Bedrock·가드레일을 기다리는 동안(5~25초)에는 연결을 잡고 있지 않다(작은 RDS의 메모리 보호).
- 풀 연결은 자동 커밋이다. 여러 문장을 묶어야 하면 `with conn.transaction():` 안에서 한 연결로 실행된다.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

REGION = os.environ.get("AWS_REGION", "ap-northeast-2")


class DbUnavailable(Exception):
    """DB가 꺼져 있거나(DB_HOST 없음) 연결할 수 없다."""


def _params() -> dict[str, Any]:
    host = os.environ.get("DB_HOST")
    if not host:
        raise DbUnavailable("DB가 꺼져 있다 (DB_HOST 없음)")
    return dict(host=host, port=int(os.environ.get("DB_PORT", "5432")), dbname=os.environ.get("DB_NAME", "tms"),
                user=os.environ.get("DB_USER", "tms_app"), connect_timeout=5, sslmode=os.environ.get("DB_SSLMODE", "require"))


def _password(p: dict[str, Any]) -> str:
    password = os.environ.get("DB_PASSWORD")
    if password is not None:
        return password
    import boto3

    return boto3.client("rds", region_name=REGION).generate_db_auth_token(DBHostname=p["host"], Port=p["port"], DBUsername=p["user"], Region=REGION)


def connect():
    """풀 밖의 단독 연결(일괄 작업·명령용). 호출한 쪽이 닫는다."""
    import psycopg

    p = _params()
    try:
        return psycopg.connect(password=_password(p), **p)
    except Exception as e:  # 연결·인증 실패
        raise DbUnavailable(f"DB 연결 실패: {type(e).__name__}") from e


_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    """처음 쓸 때 만든다. 새 연결마다 IAM 토큰을 새로 받는다(토큰은 접속할 때만 필요하고, 열린 연결은 토큰이 만료돼도 그대로 쓴다)."""
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is None:
            import psycopg
            from psycopg_pool import ConnectionPool

            p = _params()

            class _Conn(psycopg.Connection):
                @classmethod
                def connect(cls, conninfo: str = "", **kwargs: Any):  # noqa: ANN206
                    return super().connect(conninfo, **{**kwargs, "password": _password(p)})

            _pool = ConnectionPool(
                connection_class=_Conn,
                # 조회 하나의 시간 상한(기본 20초, 화면은 60초에 포기). 12-04 운영: 사업장 범위 판정 조회가 116초 → 끊고 범위를 좁히라고 안내한다
                kwargs={**p, "autocommit": True, "options": f"-c statement_timeout={int(os.environ.get('DB_STATEMENT_TIMEOUT_MS', '20000'))}"},
                min_size=int(os.environ.get("DB_POOL_MIN", "1")),
                max_size=int(os.environ.get("DB_POOL_MAX", "5")),
                timeout=float(os.environ.get("DB_POOL_TIMEOUT", "8")),  # 연결을 빌리려고 기다리는 최대 초
                max_idle=300,
                max_lifetime=1800,
                check=ConnectionPool.check_connection,  # 빌려 줄 때 끊긴 연결을 걸러 낸다
                name="tms-agent",
                open=True,
            )
    return _pool


class LeasedConn:
    """psycopg 연결처럼 쓰되, 조회 한 번·트랜잭션 하나 동안만 풀에서 빌린다.

    쓰는 곳이 부르는 것만 흉내 낸다: cursor(), transaction(), autocommit, commit(), rollback().
    """

    autocommit = True  # 풀 연결은 자동 커밋이다. commit·rollback은 할 일이 없다

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self._held = None  # transaction() 안에서만 잡고 있는 연결

    @contextmanager
    def _borrow(self) -> Iterator[Any]:
        if self._held is not None:
            yield self._held
            return
        try:
            cm = self._pool.connection()
            conn = cm.__enter__()
        except Exception as e:  # 풀 대기 시간 초과·연결 실패
            raise DbUnavailable(f"DB 연결 실패: {type(e).__name__}") from e
        try:
            yield conn
        except BaseException as e:
            cm.__exit__(type(e), e, e.__traceback__)
            raise
        else:
            cm.__exit__(None, None, None)

    @contextmanager
    def cursor(self, **kw: Any) -> Iterator[Any]:
        with self._borrow() as conn, conn.cursor(**kw) as cur:
            yield cur

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        if self._held is not None:  # 안쪽 트랜잭션은 같은 연결의 저장점
            with self._held.transaction() as tx:
                yield tx
            return
        with self._borrow() as conn:
            self._held = conn
            try:
                with conn.transaction() as tx:
                    yield tx
            finally:
                self._held = None

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


def get_conn() -> Iterator:
    """FastAPI 의존성: 빌려 쓰는 연결 손잡이 하나. 실제 연결은 쓸 때만 풀에서 빌린다."""
    try:
        pool = _get_pool()
    except DbUnavailable:
        raise
    except Exception as e:  # 풀 만들기 실패(설정 오류 등)
        raise DbUnavailable(f"DB 연결 실패: {type(e).__name__}") from e
    yield LeasedConn(pool)
