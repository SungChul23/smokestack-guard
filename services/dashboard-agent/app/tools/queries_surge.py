"""급등(12-07 결정): 최근 N시간(기본 3, 최대 24) 안에서 기준 대비 %가 짧은 사이에 크게 오른 칸을 찾는다.

정의(사용자 결정, 2026-12-07):
- 칸 n의 기준 대비 %를 30분 전·1시간 전 칸과 비교해 **어느 하나의 1.5배 이상**이면 급등.
- 그 칸(오른 뒤) 값이 **기준의 70% 이하**면 급등으로 보지 않는다(작은 값의 흔들림: 40 → 60은 정상, 50 → 75는 급등).
- 앞 칸이 **0**(정상 측정된 0)이면 배수는 '계산 불가'로 두고, 그 칸이 70%를 넘으면 급등으로 센다(12-08 E 요청 02: 0 → 200이 빠졌다). 앞 칸이 **없음**(미수신·점검·null)과는 다르다. 변화량은 %p로 함께.
- 1시간 전 비교는 **30분 전 칸이 이미 급등이었으면** 하지 않는다(100 → 150 → 150의 셋째 칸은 앞 칸의 급등이 이어진 것).
  V자(150 → 100 → 150)는 30분 전(100)보다 1.5배라 급등이다.
- 30분 전·1시간 전 값이 둘 다 없으면(미수신·점검·null) 그 칸은 계산하지 않는다. 창 안 어느 칸도 계산하지 못한 굴뚝은 '계산할 수 없음'으로 센다.
- 정상 관측(obs.v_valid_measurement)만 쓴다. 미리 모아 두지 않는다: 24시간 상한이면 전국도 굴뚝마다 50여 칸이다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.tools.core import ITEM_LABEL, SLOT, Db, Period, Scope, ToolResult, _slots, col, unit_of
from app.tools.queries import MAX_ROWS, _check_item, _meta, _round

RISE = 1.5  # 앞 칸의 몇 배 이상이면 급등
NOW_MIN = 70.0  # 그 칸이 기준의 몇 % 이하면 급등으로 보지 않는다(12-07 결정)
HOURS_DEFAULT, HOURS_MAX = 3, 24
RULE_NOTE = f"급등: 30분 전 또는 1시간 전보다 50% 이상 오름({RISE}배 이상, 앞 칸이 0이면 배수는 계산 불가), 그 칸이 기준의 {int(NOW_MIN)}%를 넘을 때만, 이미 오른 뒤 이어진 칸은 빼고, 정상 관측만."


def surge_window(hours: int | None, now: datetime, as_of: datetime | None) -> Period:
    h = max(1, min(int(hours or HOURS_DEFAULT), HOURS_MAX))
    end = (as_of + SLOT) if as_of else now
    start = end - timedelta(hours=h)
    return Period("surge", f"최근 {h}시간({start:%m-%d %H:%M} ~ {(end - SLOT):%H:%M})", start, end, _slots(start, end))


def _jumps(series: dict[datetime, float], window_start: datetime) -> tuple[list[dict], bool]:
    """(창 안 급등 칸들, 창 안에 계산한 칸이 하나라도 있나). series: 시각 → 기준 대비 %(창 시작 90분 전부터)."""
    jumped: dict[datetime, bool] = {}
    out, computed = [], False
    half, hour = timedelta(minutes=30), timedelta(hours=1)
    for t in sorted(series):
        r, b30, b60 = series[t], series.get(t - half), series.get(t - hour)
        high = r > NOW_MIN
        c30 = high and b30 is not None and (b30 == 0 or r >= RISE * b30)  # 0에서 오른 것도 급등(배수는 계산 불가)
        c60 = high and not c30 and b60 is not None and (b60 == 0 or r >= RISE * b60) and not jumped.get(t - half, False)
        jumped[t] = c30 or c60
        if t < window_start:
            continue
        computed = computed or b30 is not None or b60 is not None
        if jumped[t]:
            base = b30 if c30 else b60
            out.append({"at": t, "before_pct": base, "after_pct": r, "gap": "30분" if c30 else "1시간", "times": r / base if base else None, "delta_pp": r - base})
    return out, computed


def surge(db: Db, scope: Scope, item: str, hours: int | None, now: datetime, as_of: datetime | None, *, now_stage: dict[str, str] | None = None, grade: str | None = None,
          or_above: bool = False, top_n: int | None = None, still: bool = False) -> ToolResult:
    """now_stage·grade: 굴뚝 → 지금 단계, 그 단계(or_above면 그 이상)인 굴뚝만.
    still: 지금(최신 칸)도 오르기 전의 1.5배 이상이고 70%를 넘는 급등만(12-10: 06:30에 182.8%까지 올랐다 내려온 곳이 '상승 조짐' 1위였다)."""
    _check_item(item)
    period = surge_window(hours, now, as_of)
    where, sp = scope.sql()
    rows = db.query(
        f"""
        WITH st AS (
          SELECT s.stack_key, s.stack_code, si.site_id, si.display_name, si.region_sido, si.region_sigungu
          FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}
        )
        SELECT st.stack_key, st.stack_code, st.site_id, st.display_name, st.region_sido, st.region_sigungu, v.measured_at, v.ratio_pct, v.value
        FROM st LEFT JOIN LATERAL (
          SELECT m.measured_at, m.ratio_pct, m.value FROM obs.v_valid_measurement m
          WHERE m.stack_key = st.stack_key AND m.item = %s AND m.measured_at >= %s AND m.measured_at < %s AND m.ratio_pct IS NOT NULL
        ) v ON TRUE
        """,
        [*sp, item, period.start - timedelta(minutes=90), period.end],
    )
    stacks: dict[str, dict] = {}
    for r in rows:
        s = stacks.setdefault(r["stack_key"], {"row": r, "series": {}, "value": {}})
        if r["measured_at"] is not None:
            s["series"][r["measured_at"]] = float(r["ratio_pct"])
            s["value"][r["measured_at"]] = r["value"]
    if grade:
        from app.tools.queries_facts import STAGES

        want = STAGES[: STAGES.index(grade) + 1] if or_above else (grade,)
        stacks = {k: s for k, s in stacks.items() if (now_stage or {}).get(k) in want}
    hits, n_uncomputed, n_back = [], 0, 0
    last = period.end - SLOT
    for key, s in stacks.items():
        jumps, computed = _jumps(s["series"], period.start)
        if not computed:
            n_uncomputed += 1
        if not jumps:
            continue
        if still:
            cur = s["series"].get(last)
            jumps = [j for j in jumps if cur is not None and cur > NOW_MIN and cur >= RISE * j["before_pct"]]
            if not jumps:
                n_back += 1
                continue
        top = max(jumps, key=lambda j: (j["times"] is None, j["times"] or 0, j["after_pct"]))  # 0에서 오른 것을 가장 큰 급등으로
        r = s["row"]
        hits.append({"subject": f"{r['display_name']} 굴뚝 {r['stack_code']}", "stack_key": key, "site_id": r["site_id"],
                     "region": " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x), "at": top["at"], "gap": top["gap"],
                     "before_pct": _round(top["before_pct"], 1), "after_pct": _round(top["after_pct"], 1), "times": _round(top["times"], 2) if top["times"] is not None else "계산 불가(앞 칸 0)", "delta_pp": _round(top["delta_pp"], 1),
                     "value": _round(s["value"].get(top["at"])), "n_jumps": len(jumps), **({"now_pct": _round(s["series"][last], 1)} if still else {})})
    hits.sort(key=lambda x: (not isinstance(x["times"], str), -(x["times"] if isinstance(x["times"], float | int) else 0), -(x["after_pct"] or 0), x["subject"]))
    cols = [col("subject", "굴뚝"), col("at", "급등 시각"), col("gap", "비교"), col("before_pct", "앞 칸 기준 대비", "%"), col("after_pct", "그 칸 기준 대비", "%"),
            col("delta_pp", "오른 폭", "%p"), col("times", "배"), col("value", "그 칸 값", unit_of(item)), col("n_jumps", "창 안 급등 칸"), col("region", "지역")]
    n_hits = len(hits)
    if still:
        cols.insert(1, col("now_pct", "지금 기준 대비", "%"))
    if grade:
        cols.insert(1, col("stage", "지금 단계"))
        hits = [{**h, "stage": now_stage[h["stack_key"]]} for h in hits]
    hits = hits[: int(top_n)] if top_n else hits
    summary = {"n_stacks": len(stacks), "n_matched": n_hits, "n_uncomputed": n_uncomputed, "hours": int(round((period.end - period.start).total_seconds() / 3600)),
               "rise": RISE, "now_min": NOW_MIN}
    status = "ok" if hits else "empty"
    res = ToolResult("surge", status, f"{scope.label} {ITEM_LABEL[item]} 급등 굴뚝", cols, hits[:MAX_ROWS], summary, _meta(item, period, as_of), notices=[RULE_NOTE])
    if grade:
        res.summary["condition"] = f"지금 {grade}{' 이상' if or_above else ''}"
        res.title = f"{scope.label} 지금 {grade}{' 이상' if or_above else ''}인 굴뚝 중 {ITEM_LABEL[item]} 급등"
        res.notices.append(f"지금 {grade}{' 이상' if or_above else ''}인 굴뚝 {len(stacks)}곳 중 급등한 곳은 {n_hits}곳입니다.")
    if still:
        res.notices.append("지금도 오르기 전의 1.5배 이상인 곳만 골랐습니다." + (f" 급등했다가 내려왔거나 지금 값이 없는 {n_back}곳은 뺐습니다." if n_back else ""))
    if len(hits) > MAX_ROWS:
        res.notices.append(f"급등한 굴뚝 {len(hits)}곳 중 크게 오른 순으로 {MAX_ROWS}곳만 보여 드립니다.")
    if hours and int(hours) > HOURS_MAX:
        res.notices.append(f"급등은 최근 {HOURS_MAX}시간까지만 봅니다.")
    return res
