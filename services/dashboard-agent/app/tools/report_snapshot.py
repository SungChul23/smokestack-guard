"""전국 일일 리포트 스냅샷(spec 322, 결정 2026-12-01).

- 일일 배치(app/jobs/daily_report.py)가 전날 전국 리포트를 미리 만들어 RDS `app.report_snapshot`에 둔다.
- 카드("요약·보고 → 일일 요약", 범위 전국)는 날짜로 꺼내 준다. 없으면 그 자리에서 만들어 저장한다.
- 표가 아직 없거나(마이그레이션 전) 저장 권한이 없으면 저장은 건너뛰고 만든 결과만 돌려준다(읽기 답은 막지 않는다).
- 스냅샷은 모든 굴뚝 행을 담는다(CSV 전체 내려받기용). 화면에는 40곳만 보낸다.
- 개별 굴뚝·사업장, 오늘·이번 달처럼 진행 중인 기간은 저장하지 않는다(요청할 때마다 계산).
"""

from __future__ import annotations

import copy
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from app.tools.core import Db, Meta, Period, Scope, ToolResult, resolve_period
from app.tools.queries import MAX_ROWS
from app.tools.report import period_report, shown_rows

log = logging.getLogger("agent")
KIND, SCOPE_KEY = "daily7", "national"  # 12-09: 물질 7종 판(예전 'daily'는 NOx·SOx만 담아 다시 만든다. 지난 스냅샷은 표에 남고 읽지 않는다)
NATIONAL = Scope("national", "전국")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")


def _revive(v: Any) -> Any:
    """JSON에서 꺼낸 값의 시각 문자열을 datetime으로 되돌린다(문장 틀이 시각을 형식화한다)."""
    if isinstance(v, str) and _ISO.match(v):
        return datetime.fromisoformat(v)
    if isinstance(v, dict):
        return {k: _revive(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_revive(x) for x in v]
    return v


def to_result(payload: dict) -> ToolResult:
    p = _revive(payload)
    return ToolResult(p["tool"], p["status"], p.get("title", ""), p.get("columns", []), p.get("rows", []), p.get("summary", {}), Meta(**p.get("meta", {})), p.get("notices", []), p.get("needs"))


def load(db: Db, period_start: datetime) -> ToolResult | None:
    """저장된 스냅샷. 표가 없거나 읽기에 실패하면 None(세이브포인트 안에서 읽어 연결을 망가뜨리지 않는다)."""
    conn = getattr(db, "conn", None)
    try:
        if conn is None:
            rows = db.query("SELECT payload FROM app.report_snapshot WHERE kind = %s AND scope_key = %s AND period_start = %s", [KIND, SCOPE_KEY, period_start])
        else:
            with conn.transaction():
                rows = db.query("SELECT payload FROM app.report_snapshot WHERE kind = %s AND scope_key = %s AND period_start = %s", [KIND, SCOPE_KEY, period_start])
    except Exception as e:  # noqa: BLE001 표 없음(마이그레이션 전)·권한
        log.warning("report snapshot read skipped (%s)", type(e).__name__)
        return None
    return to_result(rows[0]["payload"]) if rows else None


def save(db: Db, result: ToolResult, period: Period) -> bool:
    """스냅샷을 저장(같은 날짜면 덮어쓴다). 실패해도 예외를 올리지 않는다."""
    from psycopg.types.json import Jsonb

    conn = getattr(db, "conn", None)
    if conn is None:
        return False
    try:
        with conn.transaction():
            db.query(
                """
                INSERT INTO app.report_snapshot (kind, scope_key, period_start, period_end, as_of, payload)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (kind, scope_key, period_start)
                DO UPDATE SET period_end = EXCLUDED.period_end, as_of = EXCLUDED.as_of, payload = EXCLUDED.payload, created_at = now()
                RETURNING 1 AS ok
                """,
                [KIND, SCOPE_KEY, period.start, period.end, result.meta.as_of, Jsonb(result.to_dict())],
            )
        if not conn.autocommit:
            conn.commit()  # 앱 연결은 자동 커밋이 아니다: 요청이 끝날 때 닫히므로 여기서 확정한다
        return True
    except Exception as e:  # noqa: BLE001 표 없음·권한
        log.warning("report snapshot save skipped (%s)", type(e).__name__)
        return False


def for_screen(full: ToolResult, stored: bool) -> ToolResult:
    """화면용: 행은 40곳까지만 보내고, 전체 행 수와 저장 여부를 요약에 적는다."""
    r = copy.copy(full)
    its = [x["id"] for x in (full.summary.get("items") or [])] or None
    shown, limited = shown_rows(full.rows, MAX_ROWS, its) if its else shown_rows(full.rows, MAX_ROWS)  # 12-09: 초과 → 최고 기준 대비 % 순, 값 없는 굴뚝은 한 줄로(예전 스냅샷도 여기서 다시 줄 세운다)
    r.rows, r.summary, r.notices = shown, {**full.summary, "n_rows_full": len(full.rows), "snapshot": {"stored": stored}}, list(full.notices)
    if "csv_rows" in full.summary:  # 화면에는 40곳의 CSV 행만 보낸다(전체는 /agent/report/daily)
        r.summary["csv_rows"] = full.summary["csv_rows"][:MAX_ROWS]
    if limited:
        r.summary["limited"] = True
        r.notices.append(f"표에는 초과가 많은 순, 같으면 기준 대비 최고가 높은 순으로 {MAX_ROWS}곳만 보여 드립니다. CSV에는 전체 {len(full.rows)}곳이 들어갑니다.")
    return r


def build(db: Db, period: Period, as_of: datetime | None) -> ToolResult:
    return period_report(db, NATIONAL, period, as_of, limit=None)


def daily_national(db: Db, now: datetime, as_of: datetime | None) -> ToolResult:
    """카드용: 어제 전국 일일 리포트. 스냅샷이 있으면 꺼내고, 없으면 만들어 저장한다."""
    period = resolve_period("yesterday", now, as_of)
    snap = load(db, period.start)
    if snap is not None:
        return for_screen(snap, stored=True)
    full = build(db, period, as_of)
    return for_screen(full, stored=save(db, full, period) if full.status == "ok" else False)


def day_national(db: Db, day: date, now: datetime, as_of: datetime | None) -> ToolResult:
    """카드용: 특정 날짜의 전국 일일 리포트. 스냅샷이 있으면 꺼내고, 없으면 만들어 저장한다."""
    period = resolve_period("date", now, as_of, day)
    snap = load(db, period.start)
    if snap is not None:
        return for_screen(snap, stored=True)
    full = build(db, period, as_of)
    complete = as_of is not None and as_of + timedelta(minutes=30) >= period.start + timedelta(days=1)  # 하루가 다 들어온 날만 저장한다
    return for_screen(full, stored=save(db, full, period) if full.status == "ok" and complete else False)


def build_and_store(db: Db, day: date, now: datetime, as_of: datetime | None) -> tuple[ToolResult, bool]:
    """배치용: 지정한 날짜의 전국 일일 리포트를 만들어 저장한다(있으면 덮어쓴다)."""
    period = resolve_period("date", now, as_of, day)
    full = build(db, period, as_of)
    return full, (save(db, full, period) if full.status == "ok" else False)


def full_rows(db: Db, day: date) -> ToolResult | None:
    """CSV 전체 내려받기용: 저장된 스냅샷 그대로(모든 굴뚝 행)."""
    return load(db, datetime.combine(day, datetime.min.time()))
