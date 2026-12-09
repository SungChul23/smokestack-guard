"""빈 칸 현황(12-06): 값이 빈 칸을 한 조회로 — 몇 칸·어떤 상태(이유 코드)·끝까지 이어진 빈 구간이 언제부터·마지막 정상.

지금은 이 한 가지 사실을 reception(missing·rate)·excluded(status)·gaps·last_ok가 조각내 갖고 있다. 모델이 '끊김·공백·미수신·
가동중지·점검'을 어느 조각인지 맞히지 않아도 되게, 사실을 한 번에 넉넉히 돌려준다(이유는 모른다: 상태 코드로 아는 것만).

- 빈 칸 = 기대 칸(기간의 30분 칸) 중 정상 값(status 0이고 값 있음)이 아닌 칸. 이유 = 상태 코드(가동중지·확인중·미수신·
  보수중·점검중·미측정·확인 불가·기타) · 정상 코드인데 값이 비어 있음 · 줄 없음(자료가 오지 않은 칸 = 기대 칸 - 받은 칸).
- 기간 끝은 최신 자료 시각에서 잘린다(core.resolve_period): 아직 오지 않은 칸은 빈 칸이 아니다.
- '끝까지 이어진 빈 구간'의 시작 = 기간 끝 전 마지막 정상 값의 다음 칸. 이유 = 기간의 마지막 칸 상태(없으면 줄 없음).
- 칸마다 줄을 만들지 않고 굴뚝별로 센다(전국 7일도 가볍게).
"""

from __future__ import annotations

from datetime import datetime

from app.tools.core import ITEM_LABEL, SLOT, Db, Period, Scope, ToolResult, col
from app.tools.queries import MAX_ROWS, _check_item, _meta, gap_runs

REASONS = {  # 열 이름 → (상태 코드, 표 머리)
    "stopped": ((1,), "가동중지"),
    "checking": ((2,), "확인중"),
    "no_signal": ((3,), "미수신"),
    "maintenance": ((4,), "보수중"),
    "inspection": ((5,), "점검중"),
    "not_monitored": ((8,), "미측정"),
    "other": ((9, 99), "확인 불가·기타"),
}
FOCUS = ("empty", *REASONS, "null_value", "no_row", "breaks")  # 줄 세우기 기준(사용자가 특정 이유를 말했을 때만)
# breaks(12-07 결정): '값이 들어오다 끊긴' = 정상 값 칸 다음 칸이 빈 칸인 횟수(값 있음 → 없음). 기간 내내 값이 없던 굴뚝과
# 빈 칸이 가장 많은 굴뚝은 따로 알린다(사람이 보고 싶은 게 '아예 안 들어온 곳'·'많이 빈 곳'일 수 있다)


def empty_cells(db: Db, scope: Scope, item: str, period: Period, focus: str, as_of: datetime | None, top_n: int | None = None) -> ToolResult:
    _check_item(item)
    if focus not in FOCUS:
        raise ValueError(f"지원하지 않는 기준입니다: {focus}")
    where, sp = scope.sql()
    counts = ",\n".join(f"count(*) FILTER (WHERE m.status_code IN ({','.join(map(str, codes))})) AS n_{k}" for k, (codes, _) in REASONS.items())
    rows = db.query(
        f"""
        WITH st AS (
          SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido
          FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}
        ), agg AS (
          SELECT m.stack_key, count(*) AS n_rows,
                 count(*) FILTER (WHERE m.status_code = 0 AND m.value IS NOT NULL) AS n_ok,
                 count(*) FILTER (WHERE m.status_code = 0 AND m.value IS NULL) AS n_null_value,
                 {counts}
          FROM obs.measurement_30m m JOIN st ON st.stack_key = m.stack_key
          WHERE m.item = %s AND m.measured_at >= %s AND m.measured_at < %s
          GROUP BY m.stack_key
        ), brk AS (
          -- 끊김: 정상 값의 다음 정상 값이 30분 뒤가 아니다(그 사이가 빈 칸). 기간 끝 바로 앞의 마지막 정상 값 다음이 기간 안이면 그것도 끊김
          SELECT v.stack_key, count(*) FILTER (WHERE v.nxt IS DISTINCT FROM v.measured_at + interval '30 minutes' AND v.measured_at + interval '30 minutes' < %s) AS n_breaks
          FROM (SELECT m.stack_key, m.measured_at, lead(m.measured_at) OVER (PARTITION BY m.stack_key ORDER BY m.measured_at) AS nxt
                FROM obs.measurement_30m m JOIN st ON st.stack_key = m.stack_key
                WHERE m.item = %s AND m.measured_at >= %s AND m.measured_at < %s AND m.status_code = 0 AND m.value IS NOT NULL) v
          GROUP BY v.stack_key
        )
        SELECT st.stack_key, st.stack_code, st.display_name, st.region_sido, coalesce(brk.n_breaks, 0) AS n_breaks,
               agg.n_rows, agg.n_ok, agg.n_null_value, {", ".join(f"agg.n_{k}" for k in REASONS)},
               tail.tail_at, tail.tail_code, c.display_ko AS tail_reason, lastok.last_ok
        FROM st LEFT JOIN agg ON agg.stack_key = st.stack_key LEFT JOIN brk ON brk.stack_key = st.stack_key
        -- 기간 마지막 줄·마지막 정상 값은 굴뚝마다 기본 키(stack_key, item, measured_at)를 거꾸로 한 줄만 읽는다(12-07 운영: '일주일 자주 끊긴 굴뚝'
        -- 20초 초과. 마지막 정상 값을 전체 이력 GROUP BY로 구해 기간과 상관없이 모든 줄을 훑었다)
        LEFT JOIN LATERAL (SELECT m.measured_at AS tail_at, m.status_code AS tail_code FROM obs.measurement_30m m
                           WHERE m.stack_key = st.stack_key AND m.item = %s AND m.measured_at >= %s AND m.measured_at < %s
                           ORDER BY m.measured_at DESC LIMIT 1) tail ON TRUE
        LEFT JOIN ref.status_code c ON c.code = tail.tail_code
        LEFT JOIN LATERAL (SELECT m.measured_at AS last_ok FROM obs.measurement_30m m
                           WHERE m.stack_key = st.stack_key AND m.item = %s AND m.measured_at < %s AND m.status_code = 0 AND m.value IS NOT NULL
                           ORDER BY m.measured_at DESC LIMIT 1) lastok ON TRUE
        """,
        [*sp, item, period.start, period.end, period.end, item, period.start, period.end, item, period.start, period.end, item, period.end],
    )
    expected = period.slots
    last_slot = period.end - SLOT
    out = []
    by_reason: dict[str, int] = {}
    for r in rows:
        n_rows, n_ok = int(r["n_rows"] or 0), int(r["n_ok"] or 0)
        x = {"subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "stack_key": r["stack_key"], "sido": r["region_sido"],
             "n_slots": expected, "n_empty": max(expected - n_ok, 0), "n_no_row": max(expected - n_rows, 0), "n_null_value": int(r["n_null_value"] or 0),
             "n_ok": n_ok, "n_breaks": int(r["n_breaks"] or 0)}
        for k in REASONS:
            x[f"n_{k}"] = int(r[f"n_{k}"] or 0)
        x["empty_pct"] = round(100 * x["n_empty"] / expected, 1) if expected else None
        x["n_check"] = x["n_maintenance"] + x["n_inspection"]
        x["n_etc"] = x["n_checking"] + x["n_not_monitored"] + x["n_other"] + x["n_null_value"]
        x["last_ok"] = r["last_ok"]
        ends_empty = expected > 0 and not (r["tail_at"] == last_slot and r["tail_code"] == 0)
        if ends_empty:  # 기간 끝까지 빈 칸이 이어진다: 마지막 정상 값의 다음 칸부터(기간 안이 아니어도 된다)
            x["empty_since"] = (r["last_ok"] + SLOT) if r["last_ok"] else None
            x["empty_reason"] = r["tail_reason"] if r["tail_at"] == last_slot else "줄 없음"
        else:
            x["empty_since"], x["empty_reason"] = None, ""
        for k in (*REASONS, "null_value", "no_row"):
            by_reason[k] = by_reason.get(k, 0) + x[f"n_{k}"]
        out.append(x)
    key = "n_empty" if focus == "empty" else f"n_{focus}"
    limit = max(1, min(int(top_n), MAX_ROWS)) if top_n else MAX_ROWS
    listed = sorted((x for x in out if x[key] > 0), key=lambda x: (-x[key], -x["n_empty"], x["subject"]))[:limit]
    label = "빈 칸" if focus == "empty" else ({k: v[1] for k, v in REASONS.items()} | {"null_value": "값 없음", "no_row": "줄 없음", "breaks": "끊김"})[focus]
    title = f"{scope.label} {ITEM_LABEL[item]} 빈 칸 현황" + ("" if focus == "empty" else f"({label} 많은 순)")
    cols = [col("subject", "굴뚝"), *([col("n_breaks", "끊김 횟수")] if focus == "breaks" else []), col("n_empty", "빈 칸"), col("empty_pct", "빈 칸 비율", "%"), col("n_stopped", "가동중지"), col("n_no_signal", "미수신"),
            col("n_check", "보수·점검"), col("n_no_row", "줄 없음"), col("n_etc", "그 밖"), col("empty_since", "끝까지 빈 구간 시작"), col("empty_reason", "그 이유"),
            col("last_ok", "마지막 정상")]
    summary = {"n_stacks": len(out), "n_with_empty": sum(1 for x in out if x["n_empty"] > 0), "n_matched": sum(1 for x in out if x[key] > 0),
               "expected_slots": expected, "focus": focus, "focus_label": label, "one_stack": scope.kind == "stack",
               "by_reason": by_reason, "n_empty_all": sum(x["n_empty"] for x in out)}
    if focus == "breaks":  # 따로 보일 것: 기간 내내 값이 없던 굴뚝, 값이 있던 굴뚝 중 빈 칸이 가장 많은 곳
        never = sorted((x for x in out if x["n_ok"] == 0), key=lambda x: x["subject"])
        most = sorted((x for x in out if x["n_ok"] > 0 and x["n_empty"] > 0), key=lambda x: (-x["n_empty"], x["subject"]))[:5]
        summary.update(n_never=len(never), never=[x["subject"] for x in never[:5]],
                       most_empty=[{"subject": x["subject"], "n_empty": x["n_empty"], "why": {k: x[f"n_{k}"] for k in ("stopped", "no_signal", "no_row") if x[f"n_{k}"]}} for x in most])
    res = ToolResult("empty_cells", "ok" if out else "empty", title, cols, listed, summary, _meta(item, period, as_of))
    if not out:
        res.notices.append("이 범위에 굴뚝이 없습니다.")
    elif not listed:
        res.notices.append(f"이 기간에 {label}이 있는 굴뚝이 없습니다.")
    if scope.kind == "stack" and out and out[0]["n_empty"]:  # 굴뚝 하나: 빈 구간 목록(언제부터 언제까지·이유)도 함께
        runs = gap_runs(db, scope, item, period, as_of)
        res.summary["runs"] = runs.rows[:20]
    return res
