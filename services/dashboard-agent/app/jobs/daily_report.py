"""일일 배치: 전날 전국 리포트를 만들어 app.report_snapshot에 저장한다(spec 322, 결정 2026-12-01).

A가 대시보드 적재 작업(tms-dashboard-load, 매일 실행)이 끝난 뒤 한 단계로 돌린다. 자료가 약 70분 늦으므로 새벽 3시(KST) 이후를 권한다.
모델·AWS(가드레일·문서 검색)를 부르지 않는다: DB 읽기(SQL)와 저장 한 번뿐이다.

  python -m app.jobs.daily_report                  # 어제(KST)
  python -m app.jobs.daily_report --date 2026-11-30  # 지정한 날(늦게 들어온 자료·다시 채운 자료가 있으면 다시 돌린다)
DB 접속은 서버와 같은 환경 변수(DB_HOST 등)를 쓴다.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def main(argv: list[str] | None = None) -> int:
    from app.db import connect
    from app.tools.core import PsycopgDb, latest_as_of
    from app.tools.report_snapshot import build_and_store

    ap = argparse.ArgumentParser(description="전날 전국 일일 리포트 스냅샷 만들기")
    ap.add_argument("--date", help="YYYY-MM-DD(기본: 어제, KST)")
    a = ap.parse_args(argv)
    now = datetime.now(KST).replace(tzinfo=None)
    day = date.fromisoformat(a.date) if a.date else (now.date() - timedelta(days=1))
    conn = connect()
    try:
        db = PsycopgDb(conn)
        as_of = latest_as_of(db)
        if as_of is None or as_of < datetime.combine(day + timedelta(days=1), datetime.min.time()) - timedelta(minutes=30):
            print(f"[daily_report] {day}: 그날 마지막 칸까지 자료가 아직 없습니다(마지막 수신 {as_of}). 지금 만들면 일부만 담깁니다.", file=sys.stderr)
        r, stored = build_and_store(db, day, now, as_of)
        print(f"[daily_report] {day} · 상태 {r.status} · 굴뚝 {len(r.rows)}곳 · 자료 기준 {as_of} · 저장 {'됨' if stored else '안 됨(표·권한 확인)'}")
        return 0 if (r.status != "ok" or stored) else 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
