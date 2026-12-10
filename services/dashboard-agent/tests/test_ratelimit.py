"""사용자별 호출 상한(2026-12-04): 넘으면 모델을 부르지 않고 안내만 한다."""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from app import ratelimit

NOW = datetime(2026, 12, 4, 15, 0)


@pytest.fixture()
def limits(monkeypatch):
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.setenv("AGENT_RATE_PER_MIN", "3")
    monkeypatch.setenv("AGENT_RATE_PER_DAY", "5")
    ratelimit.reset()


def test_per_minute_then_message(limits):
    for _ in range(3):
        assert ratelimit.check("user-a", None, NOW, use_db=False) is None
    msg = ratelimit.check("user-a", None, NOW, use_db=False)
    assert msg and "초 뒤" in msg and "카드" in msg
    assert ratelimit.check("user-b", None, NOW, use_db=False) is None  # 사람마다 따로 센다


def test_per_day(limits, monkeypatch):
    monkeypatch.setenv("AGENT_RATE_PER_MIN", "0")
    for _ in range(5):
        assert ratelimit.check("user-a", None, NOW, use_db=False) is None
    msg = ratelimit.check("user-a", None, NOW, use_db=False)
    assert msg and "한도(5회)" in msg and "12-05" in msg
    assert ratelimit.check("user-a", None, datetime(2026, 12, 5, 0, 1), use_db=False) is None  # 날이 바뀌면 다시


def test_local_and_off_not_limited(limits, monkeypatch):
    for _ in range(10):
        assert ratelimit.check("local-dev", None, NOW, use_db=False) is None
    monkeypatch.setenv("AGENT_RATE_PER_MIN", "0")
    monkeypatch.setenv("AGENT_RATE_PER_DAY", "0")
    for _ in range(10):
        assert ratelimit.check("user-z", None, NOW, use_db=False) is None


class _Conn:
    """질의 기록이 이미 n건 있다고 답하는 가짜 연결(서버가 여러 대이거나 재시작한 경우)."""

    autocommit = True

    def __init__(self, n, minute=0):
        self.n, self.minute = n, minute

    def cursor(self, **kw):
        n, minute = self.n, self.minute

        class C:
            description = True

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params):
                assert "app.query_log" in sql
                self.minute = "60 seconds" in sql

            def fetchall(self):
                return [{"n": minute if self.minute else n}]

        return C()


def test_day_counts_from_query_log(limits):
    assert ratelimit.check("user-a", _Conn(4), NOW, use_db=True) is None
    assert ratelimit.check("user-a", _Conn(5), NOW, use_db=True)  # 기록에 이미 5건이면 막는다


def test_minute_counts_from_query_log_across_servers(limits):
    # 12-04 운영: 서버가 여러 대라 메모리로만 세면 1분에 11번이 통과했다. 기록의 최근 60초도 센다
    assert ratelimit.check("user-b", _Conn(0, minute=2), NOW, use_db=True) is None
    assert "잠시 많았습니다" in ratelimit.check("user-c", _Conn(0, minute=3), NOW, use_db=True)


@pytest.mark.skipif(not os.environ.get("TEST_PG_PASSWORD"), reason="DB 시험")
def test_ask_route_returns_limited_without_model(limits, monkeypatch, pgdb):  # noqa: ARG001
    from fastapi.testclient import TestClient

    from app.auth import require_member
    from app.db import get_conn
    from app.main import app, get_bedrock

    class NoModel:
        def converse(self, **kw):
            raise AssertionError("상한을 넘으면 모델을 부르지 않는다")

    monkeypatch.setenv("AGENT_RATE_PER_MIN", "1")
    monkeypatch.setenv("AGENT_CONVERSATION_STORE", "0")
    app.dependency_overrides[require_member] = lambda: {"sub": "user-rl", "username": "rl"}
    app.dependency_overrides[get_conn] = lambda: pgdb.conn
    app.dependency_overrides[get_bedrock] = lambda: NoModel()
    try:
        c = TestClient(app)
        ratelimit.check("user-rl", None, NOW, use_db=False)  # 이번 분의 1회를 미리 썼다
        body = c.post("/agent/ask", json={"message": "지금 기준 초과한 굴뚝", "context": {}}).json()
        assert body["status"] == "limited" and "초 뒤" in body["text"]
    finally:
        app.dependency_overrides.clear()


# ── 잠깐 멈춤(12-07): 욕설 반복 · 같은 질문 공세 ─────────────────
@pytest.fixture()
def cooldown(monkeypatch):
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.setenv("AGENT_RATE_PER_MIN", "0")
    monkeypatch.setenv("AGENT_RATE_PER_DAY", "0")
    monkeypatch.setenv("AGENT_COOLDOWN_SEC", "60")
    ratelimit.reset()
    yield
    ratelimit.reset()


def test_second_abuse_stops_free_questions_for_a_minute(cooldown):
    ratelimit.note_abuse("user-a")
    assert ratelimit.check("user-a", None, NOW, use_db=False, question="어제 NOx") is None  # 한 번은 그대로
    ratelimit.note_abuse("user-a")
    msg = ratelimit.check("user-a", None, NOW, use_db=False, question="어제 NOx")
    assert msg and msg.startswith("욕설이 섞인 질문이 반복되어 잠시 자유 질문을 받지 않습니다.") and "카드로 묻기는 그대로" in msg
    assert ratelimit.check("user-b", None, NOW, use_db=False, question="어제 NOx") is None  # 다른 사용자는 그대로


def test_same_question_third_time_stops(cooldown):
    for _ in range(2):
        assert ratelimit.check("user-a", None, NOW, use_db=False, question="지금 초과 몇 개야?") is None
    assert ratelimit.check("user-a", None, NOW, use_db=False, question="다른 질문") is None
    msg = ratelimit.check("user-a", None, NOW, use_db=False, question="지금  초과 몇 개야")  # 띄어쓰기·물음표만 다른 같은 질문
    assert msg and msg.startswith("같은 질문이 짧은 시간에 반복되어")
    assert ratelimit.check("user-a", None, NOW, use_db=False, question="다른 질문 2") is not None  # 멈춤 동안은 다른 질문도


def test_cooldown_off_and_local(cooldown, monkeypatch):
    for _ in range(3):
        ratelimit.note_abuse("local-dev")
        assert ratelimit.check("local-dev", None, NOW, use_db=False, question="같은 말") is None
    monkeypatch.setenv("AGENT_COOLDOWN_SEC", "0")
    for _ in range(3):
        ratelimit.note_abuse("user-c")
        assert ratelimit.check("user-c", None, NOW, use_db=False, question="같은 말") is None


def test_is_abuse():
    from app.chat import CANNOT_TEXT, is_abuse

    assert is_abuse({"text": CANNOT_TEXT["abuse"], "status": "refused"})
    assert is_abuse({"status": "blocked", "text": "이 요청은 처리할 수 없습니다.", "trace": {"steps": [{"detail": "차단: CUSTOM_WORDS · 380ms"}]}})
    assert not is_abuse({"status": "blocked", "text": "x", "trace": {"steps": [{"detail": "차단: prompt_extraction"}]}})
    assert not is_abuse({"status": "ok", "text": "가나에너지 …"})


def test_default_is_five_per_minute(limits, monkeypatch):
    monkeypatch.delenv("AGENT_RATE_PER_MIN")
    monkeypatch.delenv("AGENT_RATE_PER_DAY")
    got = [ratelimit.check("user-a", None, NOW, use_db=False, question=f"질문 {i}") for i in range(6)]
    assert got[:5] == [None] * 5 and "초 뒤" in got[5]
