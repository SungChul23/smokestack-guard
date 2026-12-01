"""RDS 연결 (읽기 도구용). dashboard-api/app/db.py와 같은 규칙이다.

- 기본 계정 tms_app(IAM 인증): ref·obs 읽기, app 읽기·쓰기. 서버 역할에 rds-db:connect가 있어야 한다(A).
- 로컬·시험: DB_PASSWORD가 있으면 그 비밀번호로 접속한다(IAM 토큰을 만들지 않는다). DB_SSLMODE(기본 require)로 암호화를 끌 수 있다.
- 연결은 요청마다 새로 연다(짧은 읽기).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

REGION = os.environ.get("AWS_REGION", "ap-northeast-2")


class DbUnavailable(Exception):
    """DB가 꺼져 있거나(DB_HOST 없음) 연결할 수 없다."""


def connect():
    import psycopg

    host = os.environ.get("DB_HOST")
    if not host:
        raise DbUnavailable("DB가 꺼져 있다 (DB_HOST 없음)")
    port = int(os.environ.get("DB_PORT", "5432"))
    user = os.environ.get("DB_USER", "tms_app")
    params = dict(host=host, port=port, dbname=os.environ.get("DB_NAME", "tms"), user=user, connect_timeout=5, sslmode=os.environ.get("DB_SSLMODE", "require"))
    try:
        password = os.environ.get("DB_PASSWORD")
        if password is None:
            import boto3

            password = boto3.client("rds", region_name=REGION).generate_db_auth_token(DBHostname=host, Port=port, DBUsername=user, Region=REGION)
        return psycopg.connect(password=password, **params)
    except Exception as e:  # 연결·인증 실패
        raise DbUnavailable(f"DB 연결 실패: {type(e).__name__}") from e


def get_conn() -> Iterator:
    """FastAPI 의존성: 요청 하나에 연결 하나."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
