"""'왜 지금 초과로 나와?'(12-07 결정): 원인 추정이 아니라 판단 근거를 사실로 답한다.

- 가장 최근에 받은 정상 값(최근 3시간 안)과 그 시각, 허용기준, 기준 대비 % → 초과·근접·정상.
- 지금 넘은 상태가 이어지면 언제부터(최근 24시간 안).
- 그 구간(넘은 구간, 없으면 최근 값) 바로 앞에 값이 비어 있었으면 얼마나·무슨 상태였나(가동중지·점검 등, 1시간 이상일 때만): 재가동 직후 값일 수 있다.
- 기준의 200%를 넘으면 측정기 이상일 수 있다는 안내. 설비 원인은 이 자료로 알 수 없다고 밝힌다.
모델을 부르지 않는다(route.fixed_plan). 값은 obs(공개 자료 적재본)에서만 읽는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import ITEM_LABEL, LATEST_HOURS, SLOT, Db, Scope, ToolResult, resolve_period
from app.tools.queries import _check_item, _meta, _round
from app.tools.queries_limit import limit_status

GAP_MIN = timedelta(hours=1)


def why_now(db: Db, scope: Scope, item: str, now: datetime, as_of: datetime | None) -> ToolResult:
    _check_item(item)
    period = resolve_period("h24", now, as_of)
    base = limit_status(db, scope, item, period, "now", "exceed", None, as_of)
    title = f"{scope.label} {ITEM_LABEL[item]} 지금 상태의 근거"
    meta = _meta(item, resolve_period("latest", now, as_of), as_of)
    x = base.rows[0] if base.rows else None
    fresh_from = (as_of + SLOT - timedelta(hours=LATEST_HOURS)) if as_of else None
    if not x or x.get("latest_at") is None or (fresh_from and x["latest_at"] < fresh_from):
        last = x.get("latest_at") if x else None
        return ToolResult("why_now", "empty", title, [], [], {"last_ok": last, "hours": LATEST_HOURS}, meta)
    ratio = x.get("latest_ratio_pct")
    state = "자료 없음" if ratio is None else ("초과" if ratio >= 100 else ("근접" if ratio >= 90 else "정상"))
    start = x.get("exceeding_since") or x["latest_at"]  # 지금 넘은 구간의 시작(넘지 않았으면 최근 값)
    gap = _gap_before(db, scope.stack_key or "", item, start)
    summary = {"state": state, "ratio_pct": ratio, "value": x.get("latest_value"), "limit_value": x.get("limit_value"), "at": x["latest_at"],
               "since": x.get("exceeding_since"), "extreme": bool(ratio is not None and ratio > 200), **gap}
    return ToolResult("why_now", "ok", title, [], [], summary, meta)


def _gap_before(db: Db, stack_key: str, item: str, start: datetime) -> dict:
    """start 바로 앞의 빈 구간: 앞 정상 값과 start 사이가 1시간 이상이면 그 길이와 가장 많던 상태."""
    prev = db.query("SELECT max(measured_at) AS t FROM obs.v_valid_measurement WHERE stack_key = %s AND item = %s AND measured_at < %s",
                    [stack_key, item, start])[0]["t"]
    if prev is None:
        return {}
    empty = start - prev - SLOT
    if empty < GAP_MIN:
        return {}
    why = db.query(
        """SELECT c.display_ko AS reason, count(*) AS n FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
           WHERE m.stack_key = %s AND m.item = %s AND m.measured_at > %s AND m.measured_at < %s AND m.status_code <> 0
           GROUP BY 1 ORDER BY 2 DESC LIMIT 1""",
        [stack_key, item, prev, start],
    )
    return {"gap_hours": _round(empty.total_seconds() / 3600, 1), "gap_reason": why[0]["reason"] if why else "수신 기록 없음", "prev_ok": prev}
