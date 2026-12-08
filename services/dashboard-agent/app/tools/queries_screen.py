"""화면과 같은 묶음(12-08 C-2): 우선 확인 5곳·경고 목록·상승 추세 알림을 대시보드(web-v3)와 같은 기준으로.

화면 기준(web-v3 코드에서 옮김, 숫자는 화면 상수와 같게 둔다):
- '지금' = 전체 관측의 마지막 칸 하나(dashboard-api day.json의 마지막 시각). 그 칸에 값이 없으면 그 굴뚝은 '값 없음'(앞 칸으로 채우지 않는다).
- 굴뚝의 한 칸 비율 = NOx·SOx 중 큰 기준 대비 %(`model.ts stackRatioAt`). 정상 관측(상태 0)만.
- 사업장 상태 = 굴뚝들 중 가장 높은 비율과 그 단계(`siteStateAt`).
- 경고 목록 = 주의 이상 사업장, 단계 높은 순 → 비율 높은 순(`BentoDashboard sortedAlerts`). 경고 배지 숫자 = 그 사업장 수.
  우선 확인 상위 5곳 = 그 목록의 앞 5곳.
- 경고 목록의 'AI 사전 예측' 칸 = 최신 AI 판정이 AI 사전 예측(model_entry)이고 이미 90% 이상이 아닌 굴뚝이 있는 사업장(NOx·SOx).
- 상승 추세 알림(`notices.ts buildRisingNotices`): 최근 12칸(6시간) 창. 굴뚝마다 최신 값(마지막 6칸 안에서 거슬러 찾은 첫 값)과
  창 안에서 그보다 앞선 첫 값의 차이가 3%p 이상. 이미 초과는 뺀다. 사업장마다 오른 폭이 가장 큰 굴뚝 하나.
  정렬: 단계 높은 순 → 오른 폭 → 비율 → 이름.
- 다른 점: 화면은 좌표가 없는 사업장을 지도에 못 그려 목록에서도 뺀다. 에이전트는 범위의 모든 사업장을 본다.
"""

from __future__ import annotations

from datetime import datetime

from app.tools.core import GRADE_RANK, SLOT, Db, Meta, Scope, ToolResult, col, grade_of
from app.tools.ml_labels import AI_WARN_RULES
from app.tools.queries import MAX_ROWS, _round

VIEWS = ("top5", "alerts", "rising")
TOP = 5
ALERT_MIN = "주의"
RISING_WINDOW_SLOTS = 12  # 30분 × 12 = 6시간(화면 RISING_WINDOW_SLOTS)
RISING_MIN_DELTA = 3.0  # %p(화면 RISING_MIN_DELTA)
STALE_SLOTS = 6  # 최신 값을 거슬러 찾는 칸 수(화면 STALE_SLOTS, 3시간)
BOTH = "NOx·SOx 중 큰 값"
SORT_NOTE = "우선 확인·경고 목록은 화면과 같이 사업장마다 가장 높은 굴뚝의 기준 대비 %(NOx·SOx 중 큰 값)로 단계를 정하고, 단계 높은 순 → 비율 높은 순으로 줄 세웁니다."
RISING_NOTE = (f"상승 추세 알림은 화면과 같이 최근 {RISING_WINDOW_SLOTS // 2}시간 안에서 기준 대비 %가 {RISING_MIN_DELTA:g}%p 이상 오른 굴뚝을 사업장마다 하나씩 봅니다"
               f"(이미 초과인 곳은 뺍니다).")

_STACKS = """
SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu
FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}"""


def _stacks(db: Db, scope: Scope) -> list[dict]:
    where, sp = scope.sql()
    return db.query(_STACKS.format(where=where), sp)


def _series(db: Db, keys: list[str], start: datetime, end: datetime) -> dict[str, dict[datetime, float]]:
    """굴뚝 → 시각 → 그 칸 비율(NOx·SOx 중 큰 것, 정상 관측만). end 포함."""
    if not keys:
        return {}
    rows = db.query(
        """SELECT stack_key, measured_at, max(ratio_pct) AS r FROM obs.v_valid_measurement
           WHERE stack_key = ANY(%s) AND item IN ('nox', 'sox') AND measured_at >= %s AND measured_at <= %s AND ratio_pct IS NOT NULL
           GROUP BY stack_key, measured_at""",
        [keys, start, end],
    )
    out: dict[str, dict[datetime, float]] = {}
    for r in rows:
        out.setdefault(r["stack_key"], {})[r["measured_at"]] = float(r["r"])
    return out


def site_states(stacks: list[dict], now_ratio: dict[str, float]) -> list[dict]:
    """사업장마다 가장 높은 굴뚝(화면 siteStateAt). now_ratio: 굴뚝 → 마지막 칸 비율(없으면 빠짐)."""
    sites: dict[str, dict] = {}
    for s in stacks:
        site = sites.setdefault(s["site_id"], {"site_id": s["site_id"], "site": s["display_name"], "region": " ".join(x for x in (s["region_sido"], s["region_sigungu"]) if x),
                                               "ratio": None, "stack": None, "n_stacks": 0})
        site["n_stacks"] += 1
        r = now_ratio.get(s["stack_key"])
        if r is not None and (site["ratio"] is None or r > site["ratio"]):
            site["ratio"], site["stack"], site["stack_key"] = r, s["stack_code"], s["stack_key"]
    out = list(sites.values())
    for x in out:
        x["grade"] = grade_of(x["ratio"])
    return out


def alert_order(states: list[dict]) -> list[dict]:
    """주의 이상, 단계 높은 순 → 비율 높은 순(화면 sortedAlerts)."""
    low = GRADE_RANK[ALERT_MIN]
    alerts = [s for s in states if s["grade"] and GRADE_RANK[s["grade"]] >= low]
    return sorted(alerts, key=lambda s: (-GRADE_RANK[s["grade"]], -(s["ratio"] or 0)))


def rising_pick(series: dict[datetime, float], last: datetime) -> dict | None:
    """한 굴뚝의 상승(화면 buildRisingNotices의 굴뚝 한 개 부분). 없으면 None."""
    window_start = last - SLOT * (RISING_WINDOW_SLOTS - 1)
    latest_at = next((last - SLOT * i for i in range(STALE_SLOTS) if (last - SLOT * i) in series), None)
    if latest_at is None or latest_at <= window_start:
        return None
    latest = series[latest_at]
    grade = grade_of(latest)
    if grade is None or grade == "초과":
        return None
    first_at = next((t for t in sorted(series) if window_start <= t < latest_at), None)
    if first_at is None:
        return None
    delta = latest - series[first_at]
    if delta < RISING_MIN_DELTA:
        return None
    return {"ratio": latest, "at": latest_at, "prev": series[first_at], "prev_at": first_at, "delta": delta, "grade": grade}


def _ai_sites(db: Db, scope: Scope) -> tuple[set[str], datetime | None]:
    """최신 AI 판정이 AI 사전 예측이고 아직 90% 미만인 굴뚝이 있는 사업장(NOx·SOx 각 최신 판정 시각)."""
    where, sp = scope.sql()
    rows = db.query(
        f"""WITH lt AS (SELECT it.item, (SELECT max(d.measured_at) FROM ml.decision d WHERE d.item = it.item) AS t FROM unnest(ARRAY['nox','sox']) AS it(item))
            SELECT DISTINCT si.site_id, lt.t FROM lt
            JOIN ml.decision d ON d.item = lt.item AND d.measured_at = lt.t
            JOIN ref.v_stack s ON s.stack_key = d.stack_key JOIN ref.site si ON si.site_id = s.site_id
            WHERE ({where}) AND d.rule = ANY(%s) AND (d.ratio_pct IS NULL OR d.ratio_pct < 90)""",
        [*sp, sorted(AI_WARN_RULES)],
    )
    ts = [r["t"] for r in rows if r["t"]]
    return {r["site_id"] for r in rows}, (max(ts) if ts else None)


def screen(db: Db, scope: Scope, view: str, as_of: datetime | None) -> ToolResult:
    view = view if view in VIEWS else "top5"
    titles = {"top5": "우선 확인 상위 5곳", "alerts": "경고 목록(주의 이상 사업장)", "rising": "상승 추세 알림"}
    title = f"{scope.label} {titles[view]}"
    meta = Meta(item=BOTH, period_label="가장 최근 측정분(30분 한 칸)" if view != "rising" else f"최근 {RISING_WINDOW_SLOTS // 2}시간", as_of=as_of)
    if as_of is None:
        return ToolResult("screen", "empty", title=title, meta=meta, notices=["관측 자료가 아직 없습니다."])
    stacks = _stacks(db, scope)
    keys = [s["stack_key"] for s in stacks]
    if view == "rising":
        return _rising(db, stacks, keys, as_of, title, meta)
    now_ratio = {k: v[as_of] for k, v in _series(db, keys, as_of, as_of).items() if as_of in v}
    states = site_states(stacks, now_ratio)
    alerts = alert_order(states)
    counts = {g: sum(1 for s in alerts if s["grade"] == g) for g in ("초과", "위험", "경고", "주의")}
    summary = {"n_sites": len(states), "n_alert_sites": len(alerts), "n_no_value_sites": sum(1 for s in states if s["ratio"] is None),
               **{f"n_{g}": n for g, n in counts.items()}}
    rows = [{"rank": i, "site": s["site"], "stack": f"굴뚝 {s['stack']}", "grade": s["grade"], "ratio_pct": _round(s["ratio"], 1), "region": s["region"],
             "site_id": s["site_id"], "stack_key": s.get("stack_key"), "subject": f"{s['site']} 굴뚝 {s['stack']}"} for i, s in enumerate(alerts, start=1)]
    notices = [SORT_NOTE]
    if view == "alerts":
        ai, ai_at = _ai_sites(db, scope)
        summary["n_ai_sites"] = len(ai)
        summary["n_alert_or_ai_sites"] = len({s["site_id"] for s in alerts} | ai)
        if ai_at:
            summary["ai_at"] = ai_at
        for r in rows:
            r["ai"] = "AI 사전 예측" if r["site_id"] in ai else ""
        notices.append("경고 배지 숫자는 주의 이상 사업장 수입니다(굴뚝 수가 아닙니다). 'AI 사전 예측'은 최신 AI 판정이 60분 안 위험(90%) 진입을 예측한 굴뚝이 있는 사업장으로, 측정값 단계와 따로 셉니다.")
    else:
        summary["top_n"] = TOP
        rows = rows[:TOP]
    cols = [col("rank", "순위"), col("site", "사업장"), col("stack", "가장 높은 굴뚝"), col("grade", "단계"), col("ratio_pct", "기준 대비(NOx·SOx 중 큰 값)", "%"), col("region", "지역")]
    if view == "alerts":
        cols.append(col("ai", "AI 사전 예측"))
    if len(rows) > MAX_ROWS:
        notices.append(f"경고 목록 {len(rows)}곳 중 앞 {MAX_ROWS}곳만 표로 보여 드립니다.")
        rows = rows[:MAX_ROWS]
    return ToolResult("screen", "ok" if rows else "empty", title=title, columns=cols, rows=rows, summary=summary, meta=meta, notices=notices)


def _rising(db: Db, stacks: list[dict], keys: list[str], as_of: datetime, title: str, meta: Meta) -> ToolResult:
    start = as_of - SLOT * (RISING_WINDOW_SLOTS - 1)
    series = _series(db, keys, start, as_of)
    best: dict[str, dict] = {}
    for s in stacks:
        p = rising_pick(series.get(s["stack_key"], {}), as_of)
        if p is None:
            continue
        cur = best.get(s["site_id"])
        if cur is None or p["delta"] > cur["delta"] or (p["delta"] == cur["delta"] and p["ratio"] > cur["ratio"]):
            best[s["site_id"]] = {**p, "site": s["display_name"], "stack": s["stack_code"], "stack_key": s["stack_key"], "site_id": s["site_id"],
                                  "region": " ".join(x for x in (s["region_sido"], s["region_sigungu"]) if x)}
    picks = sorted(best.values(), key=lambda x: (-GRADE_RANK[x["grade"]], -x["delta"], -x["ratio"], x["site"]))
    rows = [{"rank": i, "site": p["site"], "stack": f"굴뚝 {p['stack']}", "grade": p["grade"], "prev_pct": _round(p["prev"], 1), "ratio_pct": _round(p["ratio"], 1),
             "delta_pp": _round(p["delta"], 1), "prev_at": p["prev_at"], "at": p["at"], "region": p["region"], "site_id": p["site_id"], "stack_key": p["stack_key"],
             "subject": f"{p['site']} 굴뚝 {p['stack']}"} for i, p in enumerate(picks, start=1)]
    cols = [col("rank", "순위"), col("site", "사업장"), col("stack", "굴뚝"), col("grade", "지금 단계"), col("prev_pct", "창 처음 기준 대비", "%"),
            col("ratio_pct", "최신 기준 대비", "%"), col("delta_pp", "오른 폭", "%p"), col("prev_at", "처음 시각"), col("at", "최신 시각"), col("region", "지역")]
    summary = {"n_sites": len({s["site_id"] for s in stacks}), "n_matched": len(rows), "hours": RISING_WINDOW_SLOTS // 2, "min_delta_pp": RISING_MIN_DELTA}
    notices = [RISING_NOTE]
    if len(rows) > MAX_ROWS:
        notices.append(f"상승한 사업장 {len(rows)}곳 중 앞 {MAX_ROWS}곳만 표로 보여 드립니다.")
        rows = rows[:MAX_ROWS]
    meta.start, meta.end = start, as_of + SLOT
    return ToolResult("screen", "ok" if rows else "empty", title=title, columns=cols, rows=rows, summary=summary, meta=meta, notices=notices)

