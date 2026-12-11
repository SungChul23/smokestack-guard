"""자유 입력(/agent/ask) 사용자별 호출 상한(2026-12-04). 넘으면 모델을 부르지 않는다(비용 보호).

- 분당: 서버 메모리(최근 60초)와 질의 기록(app.query_log 최근 60초) 중 큰 쪽으로 센다. 서버가 여러 대여도 기록 기준으로 막힌다(12-04 운영).
- 하루: 대화 기록이 켜진 운영 로그인은 질의 기록(app.query_log, KST 오늘)으로 센다(서버가 여러 대여도 맞다).
  기록이 꺼졌거나 DB를 못 읽으면 서버 메모리로 센다.
- 카드(/agent/card)는 모델 비용이 없어 세지 않는다. 로컬(로그인 건너뜀) 사용자는 세지 않는다.
- AGENT_RATE_PER_MIN(기본 5, 12-10에 10에서 낮춤), AGENT_RATE_PER_DAY(기본 200). 0이면 그 상한을 끈다.
- 잠깐 멈춤(12-07, Bedrock 낭비 줄이기): 욕설로 막히거나 거절된 질문이 10분 안에 2번이면 1분, 같은 질문을 60초 안에 3번째 보내면 1분 동안
  자유 질문을 받지 않는다(모델 호출 없음). 서버 메모리로 센다(질의 기록에 욕설·질문 원문 판정이 없다). AGENT_COOLDOWN_SEC(기본 60, 0이면 끔).
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Any

_lock = threading.Lock()
_minute: dict[str, deque] = defaultdict(deque)
_day: dict[str, tuple[str, int]] = {}
_abuse: dict[str, deque] = defaultdict(deque)  # 욕설로 막힌·거절된 시각
_asked: dict[str, deque] = defaultdict(deque)  # (시각, 질문 정규화)
_cool: dict[str, tuple[float, str]] = {}  # 멈춤이 풀리는 시각, 까닭
ABUSE_WINDOW, ABUSE_STRIKES = 600, 2
REPEAT_WINDOW, REPEAT_MAX = 60, 3


def _norm_q(text: str) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def _cooldown_sec() -> int:
    return _limit("AGENT_COOLDOWN_SEC", 60)


def _exempt(sub: str | None) -> bool:
    from app.conversation_store import LOCAL_SUBS

    return (sub or "") in LOCAL_SUBS or os.environ.get("AUTH_DISABLED") == "1"


def note_abuse(sub: str | None) -> None:
    """욕설로 막히거나 거절된 질문 하나(답이 끝난 뒤 부른다). 10분 안에 2번째면 1분 멈춤."""
    sec = _cooldown_sec()
    if not sec or _exempt(sub):
        return
    with _lock:
        t = time.monotonic()
        q = _abuse[sub]
        q.append(t)
        while q and t - q[0] > ABUSE_WINDOW:
            q.popleft()
        if len(q) >= ABUSE_STRIKES:
            _cool[sub] = (t + sec, "욕설이 섞인 질문이 반복되어")
            q.clear()


def _cooldown(sub: str, question: str | None) -> str | None:
    """멈춤 중이거나 이번 질문으로 멈춰야 하면 안내 문장. _lock 안에서 부른다."""
    sec = _cooldown_sec()
    if not sec:
        return None
    t = time.monotonic()
    until, why = _cool.get(sub, (0.0, ""))
    if t < until:
        return f"{why} 잠시 자유 질문을 받지 않습니다. 약 {int(until - t) + 1}초 뒤에 다시 물어봐 주십시오. 카드로 묻기는 그대로 쓸 수 있습니다."
    if question:
        q, key = _asked[sub], _norm_q(question)
        while q and t - q[0][0] > REPEAT_WINDOW:
            q.popleft()
        q.append((t, key))
        if key and sum(1 for _, k in q if k == key) >= REPEAT_MAX:  # 같은 질문 세 번째: 모델을 부르지 않고 1분 멈춤
            _cool[sub] = (t + sec, "같은 질문이 짧은 시간에 반복되어")
            q.clear()
            return f"같은 질문이 짧은 시간에 반복되어 잠시 자유 질문을 받지 않습니다. 약 {sec}초 뒤에 다시 물어봐 주십시오. 카드로 묻기는 그대로 쓸 수 있습니다."
    return None


def _limit(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _daily_from_db(conn: Any, sub: str, now_kst: datetime) -> int | None:
    from zoneinfo import ZoneInfo

    from app.conversation_store import _rows

    start = now_kst.replace(hour=0, minute=0, second=0, microsecond=0)
    if start.tzinfo is None:
        start = start.replace(tzinfo=ZoneInfo("Asia/Seoul"))
    try:
        got = _rows(conn, "SELECT count(*) AS n FROM app.query_log WHERE user_sub_hash = %s AND created_at >= %s AND route = 'ask'",
                    [hashlib.sha256(sub.encode()).hexdigest()[:32], start])
        return int(got[0]["n"]) if got else 0
    except Exception:  # noqa: BLE001 (읽기 실패면 메모리로 센다)
        return None


def _minute_from_db(conn: Any, sub: str) -> int | None:
    """최근 60초 질의 수(서버가 여러 대여도 맞게, 12-04 운영: 1분에 11번이 통과). 답이 끝난 질의만 센다."""
    from app.conversation_store import _rows

    try:
        got = _rows(conn, "SELECT count(*) AS n FROM app.query_log WHERE user_sub_hash = %s AND created_at >= now() - interval '60 seconds' AND route = 'ask'",
                    [hashlib.sha256(sub.encode()).hexdigest()[:32]])
        return int(got[0]["n"]) if got else 0
    except Exception:  # noqa: BLE001 (읽기 실패면 메모리로 센다)
        return None


def check(sub: str | None, conn: Any, now_kst: datetime, *, use_db: bool, question: str | None = None) -> str | None:
    """넘었으면 사용자에게 보일 안내 문장, 아니면 None. 통과하면 이번 호출을 센다. question: 같은 질문 반복을 센다(12-07)."""
    if _exempt(sub):
        return None
    with _lock:
        stop = _cooldown(sub, question)
    if stop:
        return stop
    per_min, per_day = _limit("AGENT_RATE_PER_MIN", 5), _limit("AGENT_RATE_PER_DAY", 200)
    day_db = _daily_from_db(conn, sub, now_kst) if (per_day and use_db) else None
    min_db = _minute_from_db(conn, sub) if (per_min and use_db) else None
    today = now_kst.date().isoformat()
    with _lock:
        t = time.monotonic()
        q = _minute[sub]
        while q and t - q[0] > 60:
            q.popleft()
        if per_min and max(len(q), min_db or 0) >= per_min:
            wait = int(60 - (t - q[0])) + 1 if q else 60
            return f"질문이 잠시 많았습니다. 약 {wait}초 뒤에 다시 물어봐 주십시오. 그동안 카드로 묻기는 그대로 쓸 수 있습니다."
        day, n = _day.get(sub, (today, 0))
        if day != today:
            n = 0
        used = max(n, day_db or 0)
        if per_day and used >= per_day:
            tomorrow = (now_kst + timedelta(days=1)).strftime("%m-%d")
            return f"오늘 자유 질문 한도({per_day}회)를 다 썼습니다. {tomorrow} 0시부터 다시 쓸 수 있습니다. 카드로 묻기는 그대로 쓸 수 있습니다."
        q.append(t)
        _day[sub] = (today, n + 1)
    return None


def reset() -> None:
    """시험용."""
    with _lock:
        _minute.clear()
        _day.clear()
        _abuse.clear()
        _asked.clear()
        _cool.clear()
