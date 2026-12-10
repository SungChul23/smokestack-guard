"""기준 대비 현황(12-06): 굴뚝마다 정상 칸의 기준 대비 %라는 한 가지 사실을 한 조회로.

지금은 이 사실을 attention(지금·기간 중 넘은·가까운 곳)·exceed_history(횟수)·exceed_duration(이어진 시간)·overnight(밤사이 새로)가
조각내 갖고 있어, 모델이 '넘은 곳·몇 번·얼마나 오래·밤사이'가 어느 조각인지 맞혀야 했다. 사실을 넉넉히 돌려주고, 무엇을 볼지는
focus(줄 세우기·거르기)만 바뀐다. 실행·정의는 기존과 같다:
- '지금'(period=latest): 굴뚝마다 기간 안 가장 최근 정상 값(list_by_condition·signal과 같은 정의). 그 밖의 기간: 기간 중 최대.
- 초과 = 비율 ≥ 100(core.is_exceed), 근접 = threshold(기본 90) 이상 100 미만, 극단값 > 200(측정 이상일 수 있다).
- 초과 횟수 = 이어진 초과 칸 묶음 수(30분 간격이면 이어짐). 지금 이어지는 초과 = 기간의 가장 최근 정상 값이 초과이고, 그 칸이 속한 묶음의 시작.
- 새로 넘음(new) = 창 시작 직전 24시간 안 마지막 정상 값이 기준 미만(또는 없음)인데 창 안에 넘은 칸이 있다(overnight와 같은 정의).
넘은 칸만 가져와 묶음을 계산하고, 나머지는 DB가 굴뚝별로 집계한다(전국 한 달도 가볍다).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import (
    EXCEED_SQL,
    GRADE_RANK,
    ITEM_LABEL,
    SLOT,
    Db,
    Period,
    Scope,
    ToolResult,
    col,
    grade_of,
    grade_range,
    is_exceed,
    unit_of,
)
from app.tools.queries import (
    EXTREME_NOTE,
    MAX_ROWS,
    NEAR_PCT,
    _check_item,
    _exceed_runs,
    _meta,
    _round,
)

FOCUS = ("now", "any", "count", "duration", "new")


def _by_site(res: ToolResult, matched: list[dict], focus: str) -> None:
    """지역 범위: 해당 굴뚝을 사업장별로 묶고, 사업장 줄에는 그 기간에 해당한 굴뚝 번호만 적는다(12-07 결정: '지난주 경기도 초과 굴뚝'.
    굴뚝마다 한 줄이면 경기도 82곳이 40줄에서 잘렸다). 사업장 순서는 굴뚝 순서(focus의 줄 세우기)에서 처음 나온 순서."""
    def fact(x: dict) -> str:
        if focus == "count":
            return f"{x['n_events']}번"
        if focus == "duration":
            return f"{x['longest_minutes']}분"
        v = x["latest_ratio_pct"] if focus == "now" else x["max_ratio_pct"]
        return "-" if v is None else f"{v}%"

    groups: dict[str, dict] = {}
    for x in matched:
        g = groups.setdefault(x["site_id"], {"group": x["site_name"], "site_id": x["site_id"], "region": x["region"], "n_hit": 0, "stacks": [], "max_ratio_pct": None, "extreme": False})
        g["n_hit"] += 1
        g["stacks"].append(f"{x['stack_code']}({fact(x)})")
        if x["max_ratio_pct"] is not None and (g["max_ratio_pct"] is None or x["max_ratio_pct"] > g["max_ratio_pct"]):
            g["max_ratio_pct"] = x["max_ratio_pct"]
        g["extreme"] = g["extreme"] or x["extreme"]
    rows = [{**g, "stacks": " · ".join(g["stacks"])} for g in groups.values()]
    what = {"count": "초과 횟수", "duration": "가장 긴 초과", "now": "지금 기준 대비"}.get(focus, "기간 최대 기준 대비")
    res.columns = [col("group", "사업장"), col("region", "지역"), col("n_hit", "해당 굴뚝 수"), col("stacks", f"굴뚝 번호({what})"), col("max_ratio_pct", "사업장 최고 기준 대비", "%")]
    res.rows = rows[:MAX_ROWS]
    res.title += " (사업장별)"
    res.summary.update(group_by="site", n_sites_matched=len(rows), n_listed=len(res.rows), top=matched[0])
    res.notices = [n for n in res.notices if "곳만 보여 드립니다" not in n]  # 굴뚝 줄이 잘렸다는 안내는 묶음에는 맞지 않다
    if any(x["extreme"] for x in matched) and EXTREME_NOTE not in res.notices:
        res.notices.append(EXTREME_NOTE)
    if len(rows) > MAX_ROWS:
        res.notices.append(f"해당하는 사업장 {len(rows)}곳 중 {MAX_ROWS}곳만 보여 드립니다.")


def limit_status(db: Db, scope: Scope, item: str, period: Period, focus: str | None, condition: str, threshold: float | None, as_of: datetime | None,
                 at_least: bool = False, grade: str | None = None, or_above: bool = False) -> ToolResult:
    """at_least: 'N% 이상'(초과 포함) 한 목록(12-07: '경고 단계(80%) 이상 몇 곳'). near는 N% 이상 100% 미만.
    grade: 등급으로 거르기(core.GRADES, 12-07 결정). '주의' = 등급이 주의인 곳, or_above면 그 등급 이상. 코드만 넣는다."""
    if grade is not None and grade not in GRADE_RANK:
        raise ValueError(f"모르는 등급입니다: {grade}")
    _check_item(item)
    focus = focus or ("now" if period.id == "latest" else "any")
    if focus not in FOCUS:
        raise ValueError(f"지원하지 않는 보기입니다: {focus}")
    if condition not in ("exceed", "near"):
        raise ValueError("조건은 초과·근접 중 하나입니다. 주의·경고 같은 판정 단계는 '곧 넘을 곳(AI 판정)'에서 봅니다.")
    near = float(threshold or NEAR_PCT)
    where, sp = scope.sql()
    base = [item, period.start, period.end]
    rows = db.query(
        f"""
        WITH st AS (
          SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu
          FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}
        ), w AS (
          SELECT v.* FROM obs.v_valid_measurement v JOIN st ON st.stack_key = v.stack_key
          WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL
        ), agg AS (
          SELECT stack_key, max(ratio_pct) AS max_ratio, count(*) AS n_valid, count(*) FILTER (WHERE ratio_pct {EXCEED_SQL}) AS n_exceed,
                 count(*) FILTER (WHERE is_extreme) AS n_extreme, max(limit_value) AS limit_value
          FROM w GROUP BY stack_key
        ), lt AS (
          SELECT DISTINCT ON (stack_key) stack_key, ratio_pct AS latest_ratio, value AS latest_value, measured_at AS latest_at FROM w ORDER BY stack_key, measured_at DESC
        ), mx AS (
          SELECT DISTINCT ON (stack_key) stack_key, value AS max_value, measured_at AS max_at FROM w ORDER BY stack_key, ratio_pct DESC, measured_at DESC
        ), bf AS (
          SELECT DISTINCT ON (v.stack_key) v.stack_key, v.ratio_pct AS before_ratio
          FROM obs.v_valid_measurement v JOIN st ON st.stack_key = v.stack_key
          WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct IS NOT NULL
          ORDER BY v.stack_key, v.measured_at DESC
        )
        SELECT st.stack_key, st.stack_code, st.site_id, st.display_name, st.region_sido, st.region_sigungu,
               agg.max_ratio, agg.n_valid, agg.n_exceed, agg.n_extreme, agg.limit_value,
               lt.latest_ratio, lt.latest_value, lt.latest_at, mx.max_value, mx.max_at, bf.before_ratio
        FROM st LEFT JOIN agg ON agg.stack_key = st.stack_key LEFT JOIN lt ON lt.stack_key = st.stack_key
        LEFT JOIN mx ON mx.stack_key = st.stack_key LEFT JOIN bf ON bf.stack_key = st.stack_key
        """,
        [*sp, *base, item, period.start - timedelta(hours=24), period.start],
    )
    over = db.query(
        f"""
        SELECT v.stack_key, v.measured_at, v.ratio_pct
        FROM obs.v_valid_measurement v JOIN ref.v_stack s ON s.stack_key = v.stack_key JOIN ref.site si ON si.site_id = s.site_id
        WHERE v.item = %s AND v.measured_at >= %s AND v.measured_at < %s AND v.ratio_pct {EXCEED_SQL} AND {where}
        ORDER BY v.stack_key, v.measured_at
        """,
        [*base, *sp],
    )
    runs_by: dict[str, list[dict]] = {}
    for r in over:
        runs_by.setdefault(r["stack_key"], []).append(r)
    latest_basis = period.id == "latest"
    out = []
    raw: dict[str, tuple] = {}  # 반올림 전 비율: 고르기와 상태 개수가 같은 값을 본다(12-07 운영: 99.96%가 목록에는 초과, 개수에는 근접 → 83곳 vs 초과 82)
    for r in rows:
        runs = _exceed_runs(runs_by.get(r["stack_key"], []))
        longest = max(runs, key=lambda x: (x["slots"], x["start"]), default=None)
        lr, mr = r["latest_ratio"], r["max_ratio"]
        raw[r["stack_key"]] = (lr, mr, r["before_ratio"])
        cur = runs[-1] if runs and is_exceed(lr) and runs[-1]["last"] == r["latest_at"] else None
        basis = lr if latest_basis else mr
        state = "자료 없음" if basis is None else ("초과" if is_exceed(basis) else ("근접" if basis >= near else "정상"))
        level = grade_of(basis)  # 등급 칸(12-07): 굴뚝마다 하나
        x = {
            "subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "stack_key": r["stack_key"], "site_id": r["site_id"], "site_name": r["display_name"], "stack_code": r["stack_code"],
            "sido": r["region_sido"], "region": " ".join(v for v in (r["region_sido"], r["region_sigungu"]) if v),
            "latest_ratio_pct": _round(lr, 1), "latest_value": _round(r["latest_value"]), "latest_at": r["latest_at"],
            "max_ratio_pct": _round(mr, 1), "max_value": _round(r["max_value"]), "max_at": r["max_at"], "limit_value": _round(r["limit_value"]),
            "n_exceed_slots": int(r["n_exceed"] or 0), "n_events": len(runs), "n_days": len({u["measured_at"].date() for u in runs_by.get(r["stack_key"], [])}),
            "longest_minutes": longest["slots"] * 30 if longest else 0, "longest_from": longest["start"] if longest else None,
            "longest_to": (longest["last"] + SLOT) if longest else None, "exceeding_since": cur["start"] if cur else None,
            "first_exceed_at": runs[0]["start"] if runs else None, "last_exceed_at": runs[-1]["last"] if runs else None,
            "before_ratio_pct": _round(r["before_ratio"], 1), "state": state, "grade": level, "extreme": int(r["n_extreme"] or 0) > 0, "n_valid": int(r["n_valid"] or 0),
        }
        out.append(x)
    low, high = (100.0, None) if condition == "exceed" else ((near, None) if at_least else (near, 100.0))

    def hit(v: float | None) -> bool:
        if grade is not None:  # 등급: 그 등급만, 또는 그 등급 이상
            if v is None:
                return False
            k, want = GRADE_RANK[grade_of(v)], GRADE_RANK[grade]
            return k >= want if or_above else k == want
        return is_exceed(v) if condition == "exceed" else v is not None and v >= low and (high is None or v <= high)

    pick = {
        "now": (lambda x: hit(raw[x["stack_key"]][0]), lambda x: (-(x["latest_ratio_pct"] or 0), x["subject"])),
        "any": (lambda x: hit(raw[x["stack_key"]][1]), lambda x: (-(x["max_ratio_pct"] or 0), x["subject"])),
        "count": (lambda x: x["n_events"] > 0, lambda x: (-x["n_events"], -x["n_exceed_slots"], x["subject"])),
        "duration": (lambda x: x["longest_minutes"] > 0, lambda x: (-x["longest_minutes"], x["subject"])),
        "new": (lambda x: x["n_exceed_slots"] > 0 and not is_exceed(raw[x["stack_key"]][2]), lambda x: (x["first_exceed_at"], x["subject"])),
    }[focus]
    matched = sorted((x for x in out if pick[0](x)), key=pick[1])
    listed = matched[:MAX_ROWS]
    cols_by = {
        "now": [col("subject", "굴뚝"), col("latest_ratio_pct", "지금 기준 대비", "%"), col("grade", "등급"), col("latest_value", "지금 값", unit_of(item)), col("latest_at", "측정 시각"),
                col("exceeding_since", "넘은 상태 시작"), col("limit_value", "허용기준", unit_of(item))],
        "any": [col("subject", "굴뚝"), col("max_ratio_pct", "기간 최대 기준 대비", "%"), col("grade", "등급"), col("max_value", "최대값", unit_of(item)), col("max_at", "최대 시각"),
                col("n_exceed_slots", "넘은 칸"), col("n_events", "초과 횟수"), col("latest_ratio_pct", "지금 기준 대비", "%")],
        "count": [col("subject", "굴뚝"), col("n_events", "초과 횟수"), col("n_exceed_slots", "넘은 칸"), col("n_days", "넘은 날"), col("longest_minutes", "가장 긴 초과", "분"),
                  col("max_ratio_pct", "기간 최대 기준 대비", "%"), col("last_exceed_at", "마지막")],
        "duration": [col("subject", "굴뚝"), col("longest_minutes", "가장 긴 초과", "분"), col("longest_from", "시작"), col("longest_to", "끝"), col("n_events", "초과 횟수"),
                     col("exceeding_since", "지금 이어지는 초과 시작")],
        "new": [col("subject", "굴뚝"), col("before_ratio_pct", "직전 기준 대비", "%"), col("first_exceed_at", "처음 넘은 시각"), col("max_ratio_pct", "창 최대 기준 대비", "%"),
                col("latest_ratio_pct", "가장 최근 기준 대비", "%")],
    }
    what = (f"{grade}{' 이상' if or_above else ''} 등급" if grade else
            ("허용기준 초과" if condition == "exceed" else (f"기준 {int(near)}% 이상" if at_least else f"기준 {int(near)}% 이상 근접")))
    title = {"now": f"{scope.label} {ITEM_LABEL[item]} 지금 {what} 굴뚝", "any": f"{scope.label} {ITEM_LABEL[item]} {what} 굴뚝",
             "count": f"{scope.label} {ITEM_LABEL[item]} 초과 횟수", "duration": f"{scope.label} {ITEM_LABEL[item]} 초과 지속 시간",
             "new": f"{scope.label} {ITEM_LABEL[item]} 새로 기준을 넘은 굴뚝"}[focus]
    if scope.kind == "stack":
        title = f"{scope.label} {ITEM_LABEL[item]} 기준 대비 현황"
    counts = {k: sum(1 for x in out if x["state"] == k) for k in ("초과", "근접", "정상", "자료 없음")}
    n_rep = sum(1 for x in out if x["n_valid"])
    summary = {"focus": focus, "condition": condition, "threshold": low, "at_least": at_least and condition == "near", "grade": grade, "or_above": or_above, "grade_range": grade_range(grade, or_above) if grade else None, "basis": "latest" if latest_basis else "max", "n_stacks": len(out), "n_reporting": n_rep,
               "n_matched": len(matched), "n_sites": len({x["site_id"] for x in matched}), "n_listed": len(listed), "counts": counts, "total_events": sum(x["n_events"] for x in out), "one_stack": scope.kind == "stack"}
    res = ToolResult("limit_status", "ok" if n_rep else "empty", title, cols_by[focus], listed, summary, _meta(item, period, as_of))
    if not n_rep:
        res.notices.append("이 범위·기간에는 정상 숫자 관측이 있는 굴뚝이 없습니다.")
    if len(matched) > MAX_ROWS:
        res.notices.append(f"해당하는 굴뚝 {len(matched)}곳 중 {MAX_ROWS}곳만 보여 드립니다.")
    if any(x["extreme"] for x in listed):
        res.notices.append(EXTREME_NOTE)
    if scope.kind == "region" and matched:
        _by_site(res, matched, focus)
    if scope.kind == "stack" and out:  # 굴뚝 하나: 거르지 않고 그 굴뚝의 사실을 그대로(초과가 없어도 보인다)
        res.rows = out[:1]
        if out[0]["n_events"]:
            res.summary["runs"] = [{"from": u["start"], "to": u["last"] + SLOT, "minutes": u["slots"] * 30, "max_ratio_pct": _round(u["max_ratio"], 1)}
                                   for u in _exceed_runs(runs_by.get(out[0]["stack_key"], []))][:20]
    return res
