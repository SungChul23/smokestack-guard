"""RDS 연결 (읽기 라우트용).

- 기본 계정은 tms_app(IAM 인증): ref·obs 읽기, app·rag 읽기·쓰기(012 data-model §7).
  서버 역할에 rds-db:connect가 있어야 한다(A).
- 환경 변수 DB_USER=tms_admin 이면 관리자 비밀(Secrets Manager) 방식으로 접속한다.
  권한이 열리기 전 임시·로컬 확인용이다.
- 연결 풀(2026-12-04): 서버마다 DB_POOL_MIN~DB_POOL_MAX개(기본 1~5)를 다시 쓴다.
  IAM 토큰·비밀번호는 새 연결을 만들 때만 받는다.
  요청은 짧은 읽기라 요청 동안 연결 하나를 빌리고 끝나면 돌려준다.
  결과는 라우트에서 30분 갱신 주기에 맞춰 캐시한다.
"""

import json
import os
import threading
import time
from collections.abc import Iterator

REGION = os.environ.get("AWS_REGION", "ap-northeast-2")
_PASSWORD_TTL = 300  # 비밀번호는 30일마다 바뀐다. 5분 캐시, 인증 오류가 나면 다시 읽는다
_password: dict = {"value": None, "at": 0.0}


class DbUnavailable(Exception):
    """DB가 꺼져 있거나(DB_HOST 없음) 연결할 수 없다."""


def _secret_password(secret_arn: str, *, refresh: bool = False) -> str:
    now = time.monotonic()
    if not refresh and _password["value"] and now - _password["at"] < _PASSWORD_TTL:
        return _password["value"]
    import boto3

    client = boto3.client("secretsmanager", region_name=REGION)
    value = json.loads(client.get_secret_value(SecretId=secret_arn)["SecretString"])["password"]
    _password.update(value=value, at=now)
    return value


def _iam_token(host: str, port: int, user: str) -> str:
    import boto3

    return boto3.client("rds", region_name=REGION).generate_db_auth_token(
        DBHostname=host, Port=port, DBUsername=user, Region=REGION
    )


def connect():
    """psycopg 연결을 돌려준다. 호출한 쪽이 닫는다."""
    import psycopg

    host = os.environ.get("DB_HOST")
    if not host:
        raise DbUnavailable("DB가 꺼져 있다 (DB_HOST 없음)")
    port = int(os.environ.get("DB_PORT", "5432"))
    user = os.environ.get("DB_USER", "tms_app")
    params = dict(
        host=host,
        port=port,
        dbname=os.environ.get("DB_NAME", "tms"),
        user=user,
        connect_timeout=5,
        sslmode="require",
    )
    try:
        if user == "tms_admin":
            arn = os.environ.get("DB_SECRET_ARN")
            if not arn:
                raise DbUnavailable("DB_SECRET_ARN 없음")
            try:
                return psycopg.connect(password=_secret_password(arn), **params)
            except psycopg.OperationalError:
                return psycopg.connect(password=_secret_password(arn, refresh=True), **params)
        return psycopg.connect(password=_iam_token(host, port, user), **params)
    except DbUnavailable:
        raise
    except Exception as e:  # 연결·인증·비밀 읽기 실패
        raise DbUnavailable(f"DB 연결 실패: {type(e).__name__}") from e


_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    """처음 쓸 때 만든다. 새 연결마다 connect()와 같은 방식으로 비밀번호를 받는다
    (IAM 토큰 또는 관리자 비밀)."""
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is None:
            import psycopg
            from psycopg_pool import ConnectionPool

            if not os.environ.get("DB_HOST"):
                raise DbUnavailable("DB가 꺼져 있다 (DB_HOST 없음)")

            class _Conn(psycopg.Connection):
                @classmethod
                def connect(cls, conninfo: str = "", **kwargs):  # noqa: ANN206
                    host, port, user = kwargs["host"], kwargs["port"], kwargs["user"]
                    if user == "tms_admin":
                        arn = os.environ.get("DB_SECRET_ARN")
                        try:
                            return super().connect(
                                conninfo, **{**kwargs, "password": _secret_password(arn)}
                            )
                        except psycopg.OperationalError:
                            return super().connect(
                                conninfo,
                                **{**kwargs, "password": _secret_password(arn, refresh=True)},
                            )
                    return super().connect(
                        conninfo, **{**kwargs, "password": _iam_token(host, port, user)}
                    )

            _pool = ConnectionPool(
                connection_class=_Conn,
                kwargs=dict(
                    host=os.environ["DB_HOST"],
                    port=int(os.environ.get("DB_PORT", "5432")),
                    dbname=os.environ.get("DB_NAME", "tms"),
                    user=os.environ.get("DB_USER", "tms_app"),
                    connect_timeout=5,
                    sslmode=os.environ.get("DB_SSLMODE", "require"),
                ),
                min_size=int(os.environ.get("DB_POOL_MIN", "1")),
                max_size=int(os.environ.get("DB_POOL_MAX", "5")),
                timeout=float(os.environ.get("DB_POOL_TIMEOUT", "8")),
                max_idle=300,
                max_lifetime=1800,
                check=ConnectionPool.check_connection,
                name="tms-api",
                open=True,
            )
    return _pool


def get_conn() -> Iterator:
    """FastAPI 의존성: 요청 동안 풀에서 연결 하나를 빌린다.

    끝나면 돌려준다(커밋하지 않은 것은 되돌린다).
    """
    try:
        pool = _get_pool()
        cm = pool.connection()
        conn = cm.__enter__()
    except DbUnavailable:
        raise
    except Exception as e:  # 풀 대기 시간 초과·연결 실패
        raise DbUnavailable(f"DB 연결 실패: {type(e).__name__}") from e
    try:
        yield conn
    except BaseException as e:  # 라우트 오류: 되돌리고 돌려준다
        cm.__exit__(type(e), e, e.__traceback__)
        raise
    else:
        if not conn.closed:
            # 라우트가 커밋하지 않은 것은 남기지 않는다(예전: 닫을 때 버려짐과 같음)
            conn.rollback()
        cm.__exit__(None, None, None)
