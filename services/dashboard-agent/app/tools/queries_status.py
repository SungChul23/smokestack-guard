"""대상 하나의 지금 상태, 지역의 사업장·굴뚝 수(12-10, 반복형 에이전트의 data_status·data_info).

- 지금 상태: 굴뚝이 최근 7일 안에 보낸 물질마다 한 줄. 가장 최근 칸이 정상이면 값·기준 대비·단계, 아니면 측정 상태와 마지막 정상 값.
- 최신 칸에 자료가 없으면 '정상'이 아니라 '최신 칸 없음'이다. 허용기준이 없으면 단계를 붙이지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import (
    ALL_ITEMS,
    ITEM_LABEL,
    Db,
    Meta,
    Scope,
    ToolResult,
    col,
    grade_of,
    unit_of,
)

SEEN_DAYS = 7


def now_status(db: Db, scope: Scope, items: list[str], as_of: datetime | None) -> ToolResult:
    title = f"{scope.label} 지금 상태"
    meta = Meta(item=ITEM_LABEL[items[0]] if len(items) == 1 else "측정 물질 전체", period_label="지금(가장 최근 측정 칸)", as_of=as_of)
    if as_of is None:
        return ToolResult("now_status", "empty", title, meta=meta, notices=["들어온 측정 자료가 없습니다."])
    where, sp = scope.sql()
    rows = db.query(
        f"""
        WITH st AS (SELECT s.stack_key, s.stack_code, si.display_name FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}),
        lt AS (SELECT DISTINCT ON (m.stack_key, m.item) m.stack_key, m.item, m.measured_at, m.value, m.limit_value, m.ratio_pct, m.status_code
               FROM obs.measurement_30m m JOIN st ON st.stack_key = m.stack_key
               WHERE m.item = ANY(%s) AND m.measured_at > %s AND m.measured_at <= %s ORDER BY m.stack_key, m.item, m.measured_at DESC),
        ok AS (SELECT DISTINCT ON (m.stack_key, m.item) m.stack_key, m.item, m.measured_at, m.value, m.ratio_pct
               FROM obs.measurement_30m m JOIN st ON st.stack_key = m.stack_key
               WHERE m.item = ANY(%s) AND m.measured_at > %s AND m.measured_at <= %s AND m.status_code = 0 AND m.value IS NOT NULL
               ORDER BY m.stack_key, m.item, m.measured_at DESC)
        SELECT st.stack_key, st.stack_code, st.display_name, lt.item, lt.measured_at, lt.value, lt.limit_value, lt.ratio_pct, lt.status_code, c.display_ko,
               ok.measured_at AS ok_at, ok.value AS ok_value, ok.ratio_pct AS ok_ratio
        FROM st LEFT JOIN lt ON lt.stack_key = st.stack_key LEFT JOIN ok ON ok.stack_key = lt.stack_key AND ok.item = lt.item
        LEFT JOIN ref.status_code c ON c.code = lt.status_code
        """,
        [*sp, items, as_of - timedelta(days=SEEN_DAYS), as_of, items, as_of - timedelta(days=SEEN_DAYS), as_of])
    out, silent = [], []
    for r in rows:
        subject = f"{r['display_name']} 굴뚝 {r['stack_code']}"
        if r["item"] is None:
            silent.append(subject)
            continue
        good = r["status_code"] == 0 and r["value"] is not None and r["measured_at"] == as_of
        ratio = float(r["ratio_pct"]) if good and r["ratio_pct"] is not None else None
        state = "정상 측정" if good else ("최신 칸 없음" if r["measured_at"] < as_of else ("값 없음" if r["status_code"] == 0 else str(r["display_ko"] or "상태 이상")))
        last = None
        if not good and r["ok_at"] is not None:
            pct = f", 허용기준의 {float(r['ok_ratio']):.1f}%" if r["ok_ratio"] is not None else ""
            last = f"{r['ok_at']:%Y-%m-%d %H:%M} {float(r['ok_value']):g} {unit_of(r['item'])}{pct}"
        out.append({"subject": subject, "stack_key": r["stack_key"], "item": ITEM_LABEL[r["item"]], "order": ALL_ITEMS.index(r["item"]),
                    "value": round(float(r["value"]), 2) if good else None, "unit": unit_of(r["item"]),
                    "limit_value": float(r["limit_value"]) if r["limit_value"] is not None else None, "ratio_pct": None if ratio is None else round(ratio, 1),
                    "grade": grade_of(ratio) if ratio is not None else ("기준 없음" if good else "판단 보류"), "state": state, "at": r["measured_at"], "last_ok": last})
    out.sort(key=lambda x: (x["ratio_pct"] is None, -(x["ratio_pct"] or 0), x["subject"], x["order"]))
    for x in out:
        x.pop("order")
    cols = [col("subject", "굴뚝"), col("item", "물질"), col("value", "측정값"), col("unit", "단위"), col("limit_value", "허용기준"), col("ratio_pct", "기준 대비", "%"),
            col("grade", "단계"), col("state", "측정 상태"), col("at", "측정 시각")]
    if any(x["last_ok"] for x in out):
        cols.append(col("last_ok", "마지막 정상 값"))
    notices = []
    if silent:
        more = f" 외 {len(silent) - 5}곳" if len(silent) > 5 else ""
        notices.append(f"최근 {SEEN_DAYS}일 동안 {'이 물질의 ' if len(items) == 1 else ''}자료가 없는 굴뚝: {', '.join(silent[:5])}{more}")
    return ToolResult("now_status", "ok" if out else "empty", title, cols, out, {"n_rows_total": len(out), "n_stacks": len({r["stack_key"] for r in rows})}, meta, notices=notices)


def place_counts(db: Db, scope: Scope) -> ToolResult:
    """범위 안 사업장·굴뚝 수(기준 정보). 전국은 시·도별, 그 밖은 시·군·구별."""
    where, sp = scope.sql()
    dim = "si.region_sido" if scope.kind == "national" else "concat_ws(' ', si.region_sido, si.region_sigungu)"
    rows = db.query(f"""SELECT coalesce(nullif({dim}, ''), '지역 없음') AS place, count(DISTINCT si.site_id) AS n_sites, count(DISTINCT s.stack_key) AS n_stacks
                        FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where} GROUP BY 1 ORDER BY 3 DESC, 1""", sp)
    out = [{"place": r["place"], "n_sites": int(r["n_sites"]), "n_stacks": int(r["n_stacks"])} for r in rows]
    return ToolResult("place_counts", "ok" if out else "empty", f"{scope.label} 사업장·굴뚝 수", [col("place", "지역"), col("n_sites", "사업장 수"), col("n_stacks", "굴뚝 수")], out,
                      {"n_sites": sum(x["n_sites"] for x in out), "n_stacks": sum(x["n_stacks"] for x in out)}, Meta(), notices=[] if out else ["이 범위에 굴뚝이 있는 사업장이 없습니다."])
