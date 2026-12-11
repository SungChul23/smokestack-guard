"""반복형 에이전트의 사실 조회(12-10 설계): 발생 · 끊김 · 굴뚝 단계 · 확인 요망 · 사업장 목록.

정의(12-10 사용자 결정, 여기 한 곳):
- 발생: 조건(단계나 %)에 든 30분 칸이 이어진 구간 하나를 1번으로 센다(2시간 이어진 초과 = 1번, 4칸). 값이 빈 칸을 만나면 구간이 끊긴다.
- 끊김: 값이 있다가 비는 것을 1번으로 센다(12-07 결정). 이유를 고르면 그 측정 상태가 이어진 구간을 1번으로 센다.
- 굴뚝 단계: 굴뚝마다 물질 중 가장 높은 단계 하나. 정상은 재는 물질이 모두 정상일 때만. 일부 물질의 값(또는 허용기준)이 없고 나머지가 정상이면 '일부 확인 불가'.
- 굴뚝별(by=stack)은 굴뚝마다 한 줄이다. 발생은 물질별 횟수를 더하고, 끊김은 같은 끊김이 물질마다 겹쳐 세이지 않게 그 굴뚝에서 가장 심한 물질로 센다. 물질별로 나누려면 stack_item.
- 재는 물질: 기간 끝 앞 7일 안에 한 번이라도 자료를 보낸 물질.
- 확인 요망: 실측 위험 이상(90% 이상) + AI 사전 예측(60분 안에 90% 진입 예측).
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta

from app.tools.core import (
    ALL_ITEMS,
    GRADE_RANK,
    ITEM_LABEL,
    SLOT,
    Db,
    Meta,
    Period,
    Scope,
    ToolResult,
    col,
    grade_of,
    grade_range,
    grade_sql,
    stacks_on,
    stacks_sql,
)
from app.tools.ml_labels import AI_WARN_RULES
from app.tools.queries_empty import REASONS

MAX_ROWS = 40
SEEN = timedelta(days=7)
ARRIVED_MIN = 80  # 와야 할 자료가 이 %보다 적게 왔으면 횟수를 다른 기간과 견주지 않는다
VALID = "(m.status_code = 0 AND m.value IS NOT NULL)"
PLACES = {"site": ("사업장", lambda r: r["display_name"]), "sido": ("시·도", lambda r: r["region_sido"] or "지역 없음"),
          "sigungu": ("시·군·구", lambda r: " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x) or "지역 없음")}
ORDERS = {"times": "n_times", "total": "n_slots", "longest": "longest"}
STAGES = ("초과", "위험", "경고", "주의", "정상", "일부 확인 불가", "값 없음")
_ST = "st.stack_key, st.stack_code, st.site_id, st.display_name, st.region_sido, st.region_sigungu"


def _items_label(items: list[str]) -> str:
    return "측정 물질 전체" if len(items) == len(ALL_ITEMS) else "·".join(ITEM_LABEL[i] for i in items)


def _meta(items: list[str], period: Period, as_of: datetime | None) -> Meta:
    return Meta(item=_items_label(items), period_label=period.label, start=period.start, end=period.end, as_of=as_of)


def _name(r: dict) -> str:
    return f"{r['display_name']} 굴뚝 {r['stack_code']}"


def _pct(v: float | None) -> float | None:
    """소수 첫째 자리. 반올림이 단계 경계를 넘으면 내린다(69.96%를 '70.0% 정상'으로 보이지 않게)."""
    if v is None:
        return None
    x = round(float(v), 1)
    return x if grade_of(x) == grade_of(float(v)) else math.floor(float(v) * 10) / 10


def _hours(slots: int) -> str:
    return f"{slots / 2:g}시간"


def condition(grade: str | None, or_above: bool, at_least: float | None, below: float | None) -> tuple[str, str]:
    """조건 → (m.ratio_pct에 거는 SQL, 사람이 읽는 글). 아무것도 없으면 초과."""
    if at_least is not None or below is not None:
        sql = " AND ".join(x for x in (f"m.ratio_pct >= {float(at_least):g}" if at_least is not None else "", f"m.ratio_pct < {float(below):g}" if below is not None else "") if x)
        return sql, " ".join(x for x in (f"기준 대비 {at_least:g}% 이상" if at_least is not None else "", f"{below:g}% 미만" if below is not None else "") if x)
    grade = grade or "초과"
    return f"({grade_sql('m.ratio_pct', grade, or_above)})", f"{grade}{' 이상' if or_above and grade != '초과' else ''}({grade_range(grade, or_above)})"


def _runs(db: Db, scope: Scope, items: list[str], period: Period, cond: str, dim: str = "") -> list[dict]:
    """조건에 든 칸의 이어진 구간을 굴뚝·물질별(dim이 있으면 시작 시각의 날짜·시간대별)로 센다."""
    where, sp = scope.sql()
    keys = "stack_key, item" if not dim else "d"
    pick = "" if not dim else (", to_char(min(measured_at), 'YYYY-MM-DD') AS d" if dim == "day" else ", extract(hour FROM min(measured_at))::int AS d")
    agg = f"""SELECT {keys}, count(*) AS n_times, sum(len) AS n_slots, max(len) AS longest, (array_agg(f ORDER BY len DESC, f))[1] AS longest_from,
                     max(t) AS last_at, max(peak) AS peak, count(DISTINCT stack_key) AS n_stacks FROM e GROUP BY {keys}"""
    return db.query(
        f"""
        WITH st AS ({stacks_sql(where)}),
        x AS (SELECT st.stack_key, m.item, m.measured_at, m.ratio_pct,
                     m.measured_at - row_number() OVER (PARTITION BY st.stack_key, m.item ORDER BY m.measured_at) * interval '30 minutes' AS run
              FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
              WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND {cond}),
        e AS (SELECT stack_key, item, run, count(*) AS len, min(measured_at) AS f, max(measured_at) AS t, max(ratio_pct) AS peak{pick} FROM x GROUP BY stack_key, item, run),
        a AS ({agg})
        """ + ("SELECT * FROM a ORDER BY d" if dim else f"SELECT a.*, {_ST.replace('st.stack_key, ', '')} FROM a JOIN st ON st.stack_key = a.stack_key"),
        [*sp, items, period.start, period.end])


def _per_stack(rows: list[dict], order: str, add: bool) -> list[dict]:
    """굴뚝·물질별 줄 → 굴뚝마다 한 줄. add면 횟수·칸을 더하고(발생), 아니면 가장 심한 물질의 줄(끊김)."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in _sorted(rows, order):
        groups[r["stack_key"]].append(r)
    out = []
    for v in groups.values():
        r = {**v[0], "items": " · ".join(ITEM_LABEL[x["item"]] + (f" {x['n_times']}번" if add and len(v) > 1 else "") for x in v)}
        if add:
            top = max(v, key=lambda x: int(x["longest"]))
            r.update(n_times=sum(int(x["n_times"]) for x in v), n_slots=sum(int(x["n_slots"]) for x in v), longest=top["longest"], longest_from=top["longest_from"],
                     peak=max(x["peak"] for x in v), last_at=max(x["last_at"] for x in v))
        out.append(r)
    return out


def _by_place(rows: list[dict], by: str) -> list[dict]:
    """굴뚝·물질별 줄을 장소별로 더한다(횟수·칸은 합, 최장·최고는 그중 가장 큰 것)."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[PLACES[by][1](r)].append(r)
    return [{"place": k, "n_times": sum(r["n_times"] for r in v), "n_slots": sum(r["n_slots"] for r in v), "longest": max(r["longest"] for r in v),
             "peak": max((r["peak"] for r in v if r.get("peak") is not None), default=None), "last_at": max((r["last_at"] for r in v if r.get("last_at")), default=None),
             "n_stacks": len({r["stack_key"] for r in v})} for k, v in groups.items()]


def _sorted(rows: list[dict], order: str, low: bool = False) -> list[dict]:
    first = ORDERS[order]
    rest = [k for k in ("n_times", "n_slots", "longest") if k != first]
    sign = 1 if low else -1
    return sorted(rows, key=lambda r: (sign * int(r[first]), *(-int(r[k]) for k in rest), str(r.get("place") or r.get("stack_key")), str(r.get("item"))))


def _arrived(db: Db, scope: Scope, items: list[str], period: Period) -> float | None:
    """기간에 와야 할 칸 중 실제로 온 칸의 비율(%). 상태가 비정상인 칸도 온 것이다. 많이 비면 횟수가 실제보다 적게 나온다."""
    where, sp = scope.sql()
    n_pairs = sum(1 for p in _pairs(db, scope, items, period.end, period.start) if p["item"])
    if not n_pairs or not period.slots:
        return None
    n = db.query(f"""WITH st AS ({stacks_sql(where)}) SELECT count(*) AS n FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
                     WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s""", [*sp, items, period.start, period.end])[0]["n"]
    return round(100 * int(n) / (n_pairs * period.slots), 1)


def events(db: Db, scope: Scope, items: list[str], period: Period, as_of: datetime | None, *, grade: str | None = None, or_above: bool = False,
           at_least: float | None = None, below: float | None = None, by: str = "stack", order: str = "times", top_n: int | None = None) -> ToolResult:
    """발생: 조건에 든 적이 몇 번·몇 칸·얼마나 오래."""
    cond, label = condition(grade, or_above, at_least, below)
    dim = by if by in ("day", "hour_of_day") else ""
    rows = _runs(db, scope, items, period, f"{VALID} AND {cond}", dim)
    title = f"{scope.label} {_items_label(items)} {label} 발생"
    meta = _meta(items, period, as_of)
    notice = "이어진 구간 하나를 1번으로 셌습니다(한 칸은 30분). 값이 빈 칸의 상태는 알 수 없어 세지 않았습니다."
    got = _arrived(db, scope, items, period)
    gap = f"이 기간은 와야 할 자료의 {got:g}%만 들어와 횟수가 실제보다 적을 수 있고, 다른 기간과 횟수로 견줄 수 없습니다. " if got is not None and got < ARRIVED_MIN else ""
    if not rows:
        return ToolResult("events", "empty", title, [], [], {"line": f"{gap}{period.label}에 {label}인 칸이 없습니다.", "n_times": 0, "n_slots": 0, "n_hit_stacks": 0}, meta, notices=[notice])
    if dim:
        out = [{"d": r["d"] if dim == "day" else f"{r['d']:02d}시", "n_times": int(r["n_times"]), "n_stacks": int(r["n_stacks"]), "peak": _pct(r["peak"])} for r in rows]
        total = sum(x["n_times"] for x in out)
        top = max(out, key=lambda x: x["n_times"])
        cols = [col("d", "날짜" if dim == "day" else "시간대"), col("n_times", "시작된 횟수", "번"), col("n_stacks", "굴뚝 수"), col("peak", "최고 기준 대비", "%")]
        return ToolResult("events", "ok", title, cols, out, {"line": f"{gap}{label} 구간이 모두 {total}번 시작됐고, 가장 많은 {cols[0]['label']}는 {top['d']}({top['n_times']}번)입니다.",
                                                             "n_times": total, "n_rows_total": len(out)}, meta, notices=[notice, "시작된 때를 기준으로 나눴습니다."])
    n_times, n_slots = sum(int(r["n_times"]) for r in rows), sum(int(r["n_slots"]) for r in rows)
    n_st, n_si = len({r["stack_key"] for r in rows}), len({r["site_id"] for r in rows})
    merged = by == "stack"
    by = "stack" if by == "stack_item" else by
    groups = _sorted(_per_stack(rows, order, add=True) if merged else (rows if by == "stack" else _by_place(rows, by)), order)
    shown = groups[: min(int(top_n or MAX_ROWS), MAX_ROWS)]
    out = [{"place": _name(r) if by == "stack" else r["place"], **({"item": r["items"] if merged else ITEM_LABEL[r["item"]], "stack_key": r["stack_key"], "site_id": r["site_id"]} if by == "stack" else {"n_stacks": r["n_stacks"]}),
            "n_times": int(r["n_times"]), "n_slots": int(r["n_slots"]), "longest": int(r["longest"]), "peak": _pct(r["peak"]), "last_at": r["last_at"],
            **({"longest_from": r["longest_from"]} if by == "stack" else {})} for r in shown]
    cols = [col("place", "굴뚝" if by == "stack" else PLACES[by][0]), *([col("item", "물질")] if by == "stack" else [col("n_stacks", "굴뚝 수")]),
            col("n_times", "횟수", "번"), col("n_slots", "칸 수", "칸"), col("longest", "가장 오래", "칸"), *([col("longest_from", "그 구간의 시작")] if by == "stack" else []),
            col("peak", "최고 기준 대비", "%"), col("last_at", "마지막 시각")]
    x = out[0]
    how = {"times": "가장 잦은", "total": "칸이 가장 많은", "longest": "가장 오래 이어진"}[order]
    line = (f"{gap}{label}: 모두 {n_times}번({n_slots}칸), 굴뚝 {n_st}곳·사업장 {n_si}곳입니다. {how} 곳은 {x['place']}{'(' + x['item'] + ')' if 'item' in x else ''}로 "
            f"{x['n_times']}번, {x['n_slots']}칸, 가장 길게 {_hours(x['longest'])}입니다.")
    return ToolResult("events", "ok", title, cols, out, {"line": line, "n_times": n_times, "n_slots": n_slots, "n_hit_stacks": n_st, "n_hit_sites": n_si, "n_rows_total": len(groups)}, meta, notices=[notice])


def _pairs(db: Db, scope: Scope, items: list[str], end: datetime, since: datetime) -> list[dict]:
    """재는 굴뚝·물질: 기간 끝 앞 7일(기간이 더 길면 기간) 안에 자료를 보낸 것. 자료가 없는 굴뚝은 item이 null인 한 줄.
    있는지만 보면 되므로 다 읽지 않는다(7일치 211만 줄을 읽어 운영에서 '수원' 17초, '값이 끊긴 곳' 21초, 12-10).
    전국은 기간 끝부터 2시간 간격의 칸만 읽는다(값이 없어도 칸마다 줄이 있어, 실제 자료 6,782쌍이 전부 읽은 것과 같았다). 나머지는 굴뚝·물질마다 색인에서 한 줄만 찾는다."""
    where, sp = scope.sql()
    start = min(since, end - SEEN)
    if scope.kind == "national":
        slots = [end - SLOT - k * 4 * SLOT for k in range((end - start) // (4 * SLOT) + 1)]
        seen = 'SELECT DISTINCT m.stack_key COLLATE "C" AS stack_key, m.item FROM obs.measurement_30m m WHERE m.item = ANY(%s) AND m.measured_at = ANY(%s)'
        args = [items, [t for t in slots if t >= start]]
    else:
        seen = """SELECT st.stack_key, i.item FROM st CROSS JOIN unnest(%s::text[]) AS i(item) CROSS JOIN LATERAL (
                      SELECT 1 FROM obs.measurement_30m m WHERE m.stack_key = st.raw_key AND m.item = i.item AND m.measured_at >= %s AND m.measured_at < %s LIMIT 1) AS x"""
        args = [items, start, end]
    return db.query(f"WITH st AS ({stacks_sql(where)}), p AS ({seen}) SELECT {_ST}, p.item FROM st LEFT JOIN p ON p.stack_key = st.stack_key", [*sp, *args])


def missing(db: Db, scope: Scope, items: list[str], period: Period, as_of: datetime | None, *, reason: str | None = None, by: str = "stack",
            order: str = "total", top_n: int | None = None) -> ToolResult:
    """끊김: 값이 빈 칸. 끊긴 횟수·빈 칸 수·비율·가장 긴 구간을 함께."""
    slots = max(period.slots, 0)
    meta = _meta(items, period, as_of)
    word = REASONS[reason][1] if reason else "값이 빈 칸"
    title = f"{scope.label} {_items_label(items)} {word}"
    if reason:
        rows = _runs(db, scope, items, period, f"m.status_code IN ({','.join(map(str, REASONS[reason][0]))})")
        notice = f"측정 상태가 {word}인 칸만 셌고, 이어진 구간 하나를 1번으로 셌습니다(한 칸은 30분)."
    else:
        where, sp = scope.sql()
        got = {(r["stack_key"], r["item"]): r for r in db.query(
            f"""
            WITH st AS ({stacks_sql(where)}),
            ok AS (SELECT st.stack_key, m.item, m.measured_at AS t, lag(m.measured_at) OVER w AS prev, lead(m.measured_at) OVER w AS nxt
                   FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
                   WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND {VALID}
                   WINDOW w AS (PARTITION BY st.stack_key, m.item ORDER BY m.measured_at))
            SELECT stack_key, item, count(*) AS n_ok, max(t) AS last_ok,
                   count(*) FILTER (WHERE nxt IS DISTINCT FROM t + interval '30 minutes' AND t + interval '30 minutes' < %s) AS n_times,
                   max(greatest(extract(epoch FROM coalesce(nxt, %s::timestamp) - t) / 1800 - 1, CASE WHEN prev IS NULL THEN extract(epoch FROM t - %s::timestamp) / 1800 ELSE 0 END)) AS longest
            FROM ok GROUP BY stack_key, item
            """, [*sp, items, period.start, period.end, period.end, period.end, period.start])}
        rows, quiet, n_all = [], 0, 0
        for p in _pairs(db, scope, items, period.end, period.start):
            if p["item"] is None:
                quiet += 1
                continue
            n_all += 1
            g = got.get((p["stack_key"], p["item"]))
            n = slots - int(g["n_ok"]) if g else slots
            if n > 0:
                rows.append({**p, "n_times": int(g["n_times"]) if g else 0, "n_slots": n, "longest": int(g["longest"]) if g else slots, "last_at": g["last_ok"] if g else None})
        notice = "끊긴 횟수는 값이 있다가 빈 횟수입니다(한 칸은 30분). 기간 내내 값이 없던 곳은 0번이며 빈 칸 수로 봅니다."
        if quiet:
            notice += f" {'기간 끝 앞 7일' if period.start > period.end - SEEN else '이 기간'}에 {'자료를' if len(items) == len(ALL_ITEMS) else '이 물질 자료를'} 한 번도 보내지 않은 굴뚝 {quiet}곳은 여기에 들어 있지 않습니다."
    cnt = _reason_cells(db, scope, items, period) if rows and slots else {}
    if not reason:
        for r in rows:  # 행이 아예 없는 칸
            c = cnt.setdefault((r["stack_key"], r["item"]), {})
            if (gone := int(r["n_slots"]) - sum(c.values())) > 0:
                c[NO_ROW] = gone
    n_empty = sum(int(r["n_slots"]) for r in rows)
    whole = {"missing_rate": round(100 * n_empty / (n_all * slots), 1)} if not reason and n_all and slots else {}  # 결측률: 굴뚝·물질마다 들어와야 할 칸 중 값이 빈 칸
    if not rows or not slots:
        return ToolResult("missing", "empty", title, [], [], {"line": f"{period.label}에 {word + '인 칸' if reason else word}이 없습니다.", "n_hit_stacks": 0, **whole}, meta, notices=[notice])
    silent = [r for r in rows if int(r["n_slots"]) >= slots]
    merged = by == "stack"
    by = "stack" if by == "stack_item" else by
    per = rows if by == "stack" and not merged else _per_stack(rows, order, add=False)
    groups = _sorted(per if by == "stack" else _by_place(per, by), order)
    if merged or by != "stack":
        notice += " 물질이 여럿이면 굴뚝마다 가장 심한 물질로 셌습니다."
    if order == "times":
        groups = [g for g in groups if int(g["n_times"]) > 0]
    shown = groups[: min(int(top_n or MAX_ROWS), MAX_ROWS)]
    n_pairs: dict[str, int] = defaultdict(int)
    for r in per:
        if by != "stack":
            n_pairs[PLACES[by][1](r)] += 1
    out = [{"place": _name(r) if by == "stack" else r["place"], **({"item": ITEM_LABEL[r["item"]], "stack_key": r["stack_key"], "site_id": r["site_id"]} if by == "stack" else {"n_stacks": r["n_stacks"]}),
            "n_times": int(r["n_times"]), "n_slots": int(r["n_slots"]), "rate": round(100 * int(r["n_slots"]) / (slots * (1 if by == "stack" else n_pairs[r["place"]])), 1),
            "longest": int(r["longest"]), **({"last_at": r["last_at"]} if not reason and by == "stack" else {}), **({"items": r["items"]} if merged else {})} for r in shown]
    if by == "stack" and not reason:
        for x, r in zip(out, shown, strict=True):
            why = max(((n, k) for k, n in cnt[(r["stack_key"], r["item"])].items()), default=None)
            x["why"] = f"{why[1]} {why[0]}칸" if why else None
    cols = [col("place", "굴뚝" if by == "stack" else PLACES[by][0]), *([col("item", "물질")] if by == "stack" else [col("n_stacks", "굴뚝 수")]),
            col("n_times", "횟수" if reason else "끊긴 횟수", "번"), col("n_slots", "칸 수" if reason else "빈 칸 수", "칸"), col("rate", "기간 중 비율", "%"), col("longest", "가장 오래", "칸")]
    if merged and len(items) > 1:
        cols.append(col("items", "해당하는 물질 전부"))
    if by == "stack" and not reason:
        cols += [col("why", "가장 많은 이유"), col("last_at", "기간 안 마지막 정상 값")]
    n_st, n_si = len({r["stack_key"] for r in rows}), len({r["site_id"] for r in rows})
    summary = {"n_hit_stacks": n_st, "n_hit_sites": n_si, "n_rows_total": len(groups), "n_silent_stacks": len({r["stack_key"] for r in silent}), "expected_slots": slots, "by_reason": _by_reason(cnt), **whole}
    each = ", ".join(f"{k} {n}곳" for k, n in summary["by_reason"].items())
    rate_line = f"{period.label} 전체 결측률은 {whole['missing_rate']:g}%입니다(들어와야 할 {n_all * slots:,}칸 중 값이 빈 {n_empty:,}칸, 가동중지·점검 포함). " if whole else ""
    if not out:
        summary["line"] = f"{rate_line}상태별 굴뚝 수는 {each}입니다. 값이 있다가 끊긴 곳은 없습니다. 기간 내내 값이 없던 굴뚝은 {summary['n_silent_stacks']}곳입니다."
        return ToolResult("missing", "ok", title, cols, out, summary, meta, notices=[notice])
    x = out[0]
    how = {"times": "가장 자주", "total": "가장 많은 칸에서", "longest": "가장 오래"}[order]
    summary["line"] = (f"{rate_line}{how} {'그랬던' if reason else '값이 빈'} 곳은 {x['place']}{' ' + x['item'] if 'item' in x else ''}로 {x['n_times']}번, {x['n_slots']}칸(기간의 {x['rate']:g}%), 가장 길게 {_hours(x['longest'])}입니다. "
                       f"{word + '인 칸' if reason else word}이 있던 굴뚝은 {n_st}곳{'' if reason else ', 물질 하나라도 기간 내내 값이 없던 굴뚝은 ' + str(summary['n_silent_stacks']) + '곳'}입니다. "
                       f"상태별로 나누면 {each}입니다(한 굴뚝이 여러 상태에 들 수 있음). 자료를 보내지 않은 것은 미수신이고, 가동중지·점검·보수는 따로 봅니다.")
    return ToolResult("missing", "ok", title, cols, out, summary, meta, notices=[notice])


NO_ROW = "수집 기록 없음"  # 우리가 받은 자료에 그 칸이 없다. 사업장이 보내지 않은 것(미수신)과 다르다


def _reason_cells(db: Db, scope: Scope, items: list[str], period: Period) -> dict[tuple[str, str], dict[str, int]]:
    """굴뚝·물질마다 정상이 아닌 칸의 이유(측정 상태)별 칸 수."""
    label = {c: name for cs, name in REASONS.values() for c in cs}
    where, sp = scope.sql()
    out: dict[tuple[str, str], dict[str, int]] = {}
    for r in db.query(f"""WITH st AS ({stacks_sql(where)}) SELECT st.stack_key, m.item, m.status_code, count(*) AS n FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
                          WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND NOT coalesce({VALID}, false) GROUP BY 1, 2, 3""", [*sp, items, period.start, period.end]):
        c = out.setdefault((r["stack_key"], r["item"]), {})
        k = label.get(r["status_code"], "값 없음")
        c[k] = c.get(k, 0) + int(r["n"])
    return out


def _by_reason(cnt: dict[tuple[str, str], dict[str, int]]) -> dict[str, int]:
    """이유마다 그런 칸이 있던 굴뚝 수. '안 보내는 곳'(미수신)과 가동중지·점검을 섞지 않게(12-10 결정). 미수신을 맨 앞에."""
    got: dict[str, set[str]] = defaultdict(set)
    for (key, _item), c in cnt.items():
        for k in c:
            got[k].add(key)
    return {k: len(got[k]) for k in sorted(got, key=lambda k: (k != "미수신", -len(got[k]), k))}


def stack_stages(db: Db, scope: Scope, items: list[str], period: Period, peak: bool) -> list[dict]:
    """굴뚝마다 한 줄: 단계, 가장 높은 물질과 비율. peak면 기간 최고, 아니면 기간 안 가장 최근 정상 값."""
    where, sp = scope.sql()
    order = "m.ratio_pct DESC NULLS LAST, m.measured_at" if peak else "m.measured_at DESC"
    best = {(r["stack_key"], r["item"]): r for r in db.query(
        f"""WITH st AS ({stacks_sql(where)})
            SELECT DISTINCT ON (st.stack_key, m.item) st.stack_key, m.item, m.ratio_pct, m.measured_at FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
            WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND {VALID} ORDER BY st.stack_key, m.item, {order}""",
        [*sp, items, period.start, period.end])}
    stacks: dict[str, dict] = {}
    for p in _pairs(db, scope, items, period.end, period.start):
        s = stacks.setdefault(p["stack_key"], {**p, "n_items": 0, "n_known": 0, "ratio": None, "at": None, "top_item": None, "unknown": []})
        if p["item"] is None:
            continue
        s["n_items"] += 1
        g = best.get((p["stack_key"], p["item"]))
        if g is None or g["ratio_pct"] is None:
            s["unknown"].append(ITEM_LABEL[p["item"]])
            continue
        s["n_known"] += 1
        if s["ratio"] is None or float(g["ratio_pct"]) > s["ratio"]:
            s.update(ratio=float(g["ratio_pct"]), at=g["measured_at"], top_item=p["item"])
    for s in stacks.values():
        g = grade_of(s["ratio"])
        s["stage"] = "값 없음" if g is None else ("일부 확인 불가" if g == "정상" and s["n_known"] < s["n_items"] else g)
    every = len(items) == len(ALL_ITEMS)
    return [s for s in stacks.values() if every or s["n_items"]]  # 물질을 골랐으면 그 물질을 재지 않는 굴뚝은 '값 없음'이 아니라 대상이 아니다


def stage_counts(db: Db, scope: Scope, items: list[str], period: Period) -> dict[str, int]:
    """단계별 굴뚝 수(0곳도 함께). 표가 잘리는 '지금' 결과에 붙인다: 보이는 행을 세어 답하지 않게."""
    rows = stack_stages(db, scope, items, period, peak=False)
    return {s: sum(1 for r in rows if r["stage"] == s) for s in STAGES}


STAGE_NOTE = "굴뚝마다 재는 물질 중 가장 높은 단계 하나로 봤습니다. 정상은 재는 물질이 모두 정상일 때만이고, 일부 물질의 값이나 허용기준이 없으면 '일부 확인 불가'로 나눴습니다."


def stages(db: Db, scope: Scope, items: list[str], period: Period, as_of: datetime | None, *, by: str = "", stage: str | None = None, or_above: bool = False, below: float | None = None,
           period_b: Period | None = None, sort: str = "high", top_n: int | None = None) -> ToolResult:
    """단계별 굴뚝 수(두 시점 비교 가능), 또는 정상·값 없음·'몇 % 미만이던' 굴뚝 목록."""
    meta = _meta(items, period, as_of)
    rows = stack_stages(db, scope, items, period, peak=below is not None)
    if (stage or below is not None) and not period_b:
        return _stage_list(rows, scope, items, period, meta, stage, below, sort, top_n)
    old = stack_stages(db, scope, items, period_b, peak=False) if period_b else []

    def count(rs: list[dict]) -> dict[str, dict[str, int]]:
        got: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(STAGES, 0))
        for r in rs:
            got[PLACES[by][1](r) if by else "전체"][r["stage"]] += 1
        return got

    a, b = count(rows), count(old)
    rank = sorted(a, key=lambda k: (*(-a[k][s] for s in STAGES[:4]), k))
    total = {s: sum(v[s] for v in a.values()) for s in STAGES}
    summary: dict = {"n_stacks": len(rows), "n_rows_total": len(rank), **{f"n_{s}": n for s, n in total.items()}}
    line = f"굴뚝 {len(rows)}곳: " + " · ".join(f"{s} {total[s]}곳" for s in STAGES) + "."
    if period_b:  # 단계마다 한 줄: 이번 · 그때 · 차이(장소로 묶지 않는다)
        before = {s: sum(v[s] for v in b.values()) for s in STAGES}
        out = [{"stage": s, "now": total[s], "before": before[s], "diff": total[s] - before[s]} for s in STAGES]
        cols = [col("stage", "단계"), col("now", f"이번({period.label})", "곳"), col("before", period_b.label, "곳"), col("diff", "차이", "곳")]
        known = {r["stack_key"]: GRADE_RANK[g] for r in old if (g := grade_of(r["ratio"]))}
        both = [(known[r["stack_key"]], GRADE_RANK[g]) for r in rows if r["stack_key"] in known and (g := grade_of(r["ratio"]))]  # 두 시점 모두 값이 있는 굴뚝끼리만 늘고 준 것을 말한다
        warn_b, warn_a = sum(x >= 1 for x, _ in both), sum(y >= 1 for _, y in both)
        n_now = sum(1 for r in rows if r["ratio"] is not None)
        line = (f"두 시점 모두 값이 있는 굴뚝 {len(both)}곳에서 주의 이상은 {warn_b}곳에서 {warn_a}곳으로 {'같습니다' if warn_a == warn_b else ('늘었습니다' if warn_a > warn_b else '줄었습니다')}. "
                f"값이 있던 굴뚝은 {period_b.label} {len(known)}곳, 이번 {n_now}곳입니다.")
        if stage:  # 물은 단계의 두 시점 수를 맨 앞에
            pick = STAGES[: STAGES.index(stage) + 1] if or_above else (stage,)
            n_a, n_b = sum(total[s] for s in pick), sum(before[s] for s in pick)
            line = f"{stage}{' 이상' if or_above else ''}인 굴뚝은 {period_b.label} {n_b}곳, 이번 {n_a}곳입니다. {line}"
        if min(len(known), n_now) < 0.7 * max(len(known), n_now, 1):
            line = f"한쪽 시점에 자료가 크게 비어 전체 개수로는 비교할 수 없습니다. {line}"
        summary.update(n_both=len(both), warn_before=warn_b, warn_now=warn_a)
        return ToolResult("stages", "ok", f"{scope.label} 단계별 굴뚝 수 비교", cols, out, {**summary, "line": line}, meta, notices=[STAGE_NOTE])
    out = [{**({"place": k} if by else {}), **{f"s{i}": a[k][s] for i, s in enumerate(STAGES)}, "n_total": sum(a[k].values())} for k in rank[:MAX_ROWS]]
    cols = [*([col("place", PLACES[by][0])] if by else []), *(col(f"s{i}", s, "곳") for i, s in enumerate(STAGES)), col("n_total", "전체", "곳")]
    return ToolResult("stages", "ok" if rows else "empty", f"{scope.label} 단계별 굴뚝 수", cols, out, {**summary, "line": line}, meta, notices=[STAGE_NOTE])


def _stage_list(rows: list[dict], scope: Scope, items: list[str], period: Period, meta: Meta, stage: str | None, below: float | None, sort: str, top_n: int | None) -> ToolResult:
    if below is not None:
        hit = [r for r in rows if r["ratio"] is not None and r["ratio"] < below and r["n_known"] == r["n_items"]]
        part = sum(1 for r in rows if r["ratio"] is not None and r["ratio"] < below and r["n_known"] < r["n_items"])
        over = sum(1 for r in rows if r["ratio"] is not None and r["ratio"] >= below)
        label = f"내내 기준 대비 {below:g}% 미만"
        rest = f"{below:g}% 이상이 있던 곳 {over}곳, 일부 물질의 값이 없어 뺀 곳 {part}곳, 값이 없는 곳 {sum(1 for r in rows if r['ratio'] is None)}곳"
        note = "정상으로 측정된 칸만 봤습니다. 기간 중 값이 빈 칸의 상태는 알 수 없습니다."
    else:
        hit, label = [r for r in rows if r["stage"] == stage], str(stage)
        rest = ", ".join(f"{s} {n}곳" for s in STAGES if s != stage and (n := sum(1 for r in rows if r["stage"] == s)))
        note = STAGE_NOTE
    hit.sort(key=lambda r: ((r["ratio"] is None), (r["ratio"] or 0) * (1 if sort == "low" else -1), r["stack_key"]))
    out = [{"place": _name(r), "stack_key": r["stack_key"], "site_id": r["site_id"], "stage": r["stage"], "top_item": ITEM_LABEL.get(r["top_item"] or ""), "ratio": _pct(r["ratio"]),
            "at": r["at"], "unknown": "·".join(r["unknown"]) or None} for r in hit[: min(int(top_n or MAX_ROWS), MAX_ROWS)]]
    cols = [col("place", "굴뚝"), col("stage", "단계"), col("top_item", "가장 높은 물질"), col("ratio", "기준 대비" if below is None else "기간 최고 기준 대비", "%"), col("at", "측정 시각")]
    if any(x["unknown"] for x in out):
        cols.append(col("unknown", "값이나 기준이 없는 물질"))
    summary = {"line": f"굴뚝 {len(rows)}곳 중 {label}인 곳은 {len(hit)}곳입니다. 나머지는 {rest or '없습니다'}.", "n_stacks": len(rows), "n_hit_stacks": len(hit), "n_hit_sites": len({r["site_id"] for r in hit}),
               "n_rows_total": len(hit)}
    if stage in STAGES[1:4]:  # 이 목록에 없는 더 높은 단계(12-10: 위험만 보고 99.4%를 '가장 초과한 곳'이라고 했다)
        summary["higher"] = {s: n for s in STAGES[: STAGES.index(stage)] if (n := sum(1 for r in rows if r["stage"] == s))}
    return ToolResult("stages", "ok" if hit else "empty", f"{scope.label} {_items_label(items)} {label} 굴뚝", cols, out, summary, meta, notices=[note])


def needs_check(db: Db, scope: Scope, items: list[str], period: Period, as_of: datetime | None) -> ToolResult:
    """확인 요망: 지금 실측이 위험 이상이거나, AI가 60분 안에 위험(90%) 이상 진입을 예측한 굴뚝·물질."""
    where, sp = scope.sql()
    now = {(r["stack_key"], r["item"]): r for r in db.query(
        f"""WITH st AS ({stacks_sql(where)}) SELECT {_ST}, m.item, m.ratio_pct, m.measured_at FROM obs.measurement_30m m JOIN st ON {stacks_on(scope, "m")}
            WHERE m.item = ANY(%s) AND m.measured_at >= %s AND m.measured_at < %s AND {VALID} AND m.ratio_pct IS NOT NULL""", [*sp, items, period.start, period.end])}
    ai = db.query(
        f"""WITH st AS ({stacks_sql(where)}) SELECT {_ST}, d.item, d.ratio_pct, d.measured_at, d.entry_prob_60m FROM ml.decision d JOIN st ON {stacks_on(scope, "d")}
            WHERE d.measured_at = (SELECT max(measured_at) FROM ml.decision WHERE measured_at < %s) AND d.item = ANY(%s) AND d.rule = ANY(%s)""", [*sp, period.end, items, sorted(AI_WARN_RULES)])
    ai_at = db.query("SELECT max(measured_at) AS t FROM ml.decision WHERE measured_at < %s", [period.end])[0]["t"]
    out: list[dict] = []
    for r in now.values():
        g = grade_of(float(r["ratio_pct"]))
        if GRADE_RANK[g or "정상"] >= GRADE_RANK["위험"]:
            out.append({"place": _name(r), "stack_key": r["stack_key"], "site_id": r["site_id"], "item": ITEM_LABEL[r["item"]], "why": f"실측 {g}", "grade": g, "ratio": _pct(r["ratio_pct"]), "at": r["measured_at"], "ai_ratio": None, "prob": None})
    seen = {(x["stack_key"], x["item"]): x for x in out}
    n_real = len({x["stack_key"] for x in out})
    ai_only = []
    for d in ai:
        extra = {"ai_ratio": _pct(d["ratio_pct"]), "prob": None if d["entry_prob_60m"] is None else round(100 * float(d["entry_prob_60m"]))}
        if x := seen.get((d["stack_key"], ITEM_LABEL[d["item"]])):
            x.update(extra, why=x["why"] + " + AI 사전 예측")
            continue
        m = now.get((d["stack_key"], d["item"]))
        ai_only.append({"place": _name(d), "stack_key": d["stack_key"], "site_id": d["site_id"], "item": ITEM_LABEL[d["item"]], "why": "AI 사전 예측", "grade": grade_of(float(m["ratio_pct"])) if m else None,
                        "ratio": _pct(m["ratio_pct"]) if m else None, "at": m["measured_at"] if m else None, **extra})
    out.sort(key=lambda x: (-x["ratio"], x["stack_key"]))
    ai_only.sort(key=lambda x: (-(x["prob"] or 0), x["stack_key"]))
    n_ai = len({x["stack_key"] for x in ai_only})
    both = [*out, *ai_only]
    half = MAX_ROWS - min(len(ai_only), MAX_ROWS // 2)  # 실측이 많아도 AI 예측이 표에서 빠지지 않게
    shown = [*out[:half], *ai_only[: MAX_ROWS - min(len(out), half)]]
    cols = [col("place", "굴뚝"), col("item", "물질"), col("why", "확인할 이유"), col("ratio", "최신 실측 기준 대비", "%"), col("grade", "실측 단계"), col("at", "실측 시각"), col("ai_ratio", "AI 판정 때 기준 대비", "%"), col("prob", "60분 안 90% 진입 점수", "%")]
    n_all = len({x["stack_key"] for x in both})
    top = f" 실측이 가장 높은 곳은 {out[0]['place']} {out[0]['item']} {out[0]['ratio']:g}%({out[0]['why']})입니다." if out else ""
    summary = {"line": f"확인이 필요한 굴뚝은 {n_all}곳입니다: 실측 위험 이상 {n_real}곳, AI 사전 예측만 있는 곳 {len({x['stack_key'] for x in ai_only} - {x['stack_key'] for x in out})}곳.{top}" if both else "지금 실측 위험 이상이거나 AI가 위험 진입을 예측한 굴뚝은 없습니다.",
               "n_hit_stacks": n_all, "n_hit_sites": len({x["site_id"] for x in both}), "n_measured": n_real, "n_ai_only": n_ai, "n_rows_total": len(both)}
    notices = ["실측은 측정 물질 전체, AI 사전 예측은 NOx·SOx만 있습니다. 예측은 60분 안에 기준의 90%에 들어설지에 대한 참고값입니다."]
    if ai_at is None:
        notices.append("AI 판정 자료가 없어 실측만 봤습니다.")
    elif as_of and ai_at != as_of:
        notices.append(f"AI 판정은 {ai_at:%Y-%m-%d %H:%M} 기준으로, 최신 실측({as_of:%Y-%m-%d %H:%M})과 시각이 다릅니다.")
    return ToolResult("needs_check", "ok" if both else "empty", f"{scope.label} 확인 요망 굴뚝", cols, shown, summary, _meta(items, period, as_of), notices=notices)


def place_list(db: Db, scope: Scope, min_stacks: int | None = None) -> ToolResult:
    """범위 안 사업장 목록과 굴뚝 수(기준 정보: 측정값이 있는지와 상관없다)."""
    where, sp = scope.sql()
    rows = db.query(f"""SELECT si.site_id, si.display_name, si.region_sido, si.region_sigungu, count(*) AS n_stacks FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id
                        WHERE {where} GROUP BY si.site_id HAVING count(*) >= %s ORDER BY n_stacks DESC, si.display_name, si.site_id""", [*sp, int(min_stacks or 1)])
    n = sum(int(r["n_stacks"]) for r in rows)
    out = [{"place": r["display_name"], "site_id": r["site_id"], "region": " ".join(x for x in (r["region_sido"], r["region_sigungu"]) if x), "n_stacks": int(r["n_stacks"])} for r in rows[:MAX_ROWS]]
    named = scope.kind in ("site", "sites")  # 범위 이름에 이미 사업장이라는 말이 있다
    cond = f" 중 굴뚝이 {min_stacks}개 이상인 사업장" if min_stacks else ("" if named else " 사업장")
    return ToolResult("place_list", "ok" if rows else "empty", f"{scope.label}{cond} 목록", [col("place", "사업장"), col("region", "지역"), col("n_stacks", "굴뚝 수", "개")], out,
                      {"line": f"{scope.label}{cond}: 사업장 {len(rows)}곳, 굴뚝 {n}개입니다." if rows else f"{scope.label}{cond}: 해당하는 곳이 없습니다.", "n_hit_sites": len(rows), "n_hit_stacks": n, "n_rows_total": len(rows)}, Meta(),
                      notices=[*(["굴뚝 수가 많은 순서입니다. 굴뚝의 높이나 크기 자료는 없습니다."] if len(rows) > 1 else []), *(["이름으로 찾은 사업장입니다(업종 분류 자료는 없습니다)."] if scope.label.startswith("'") else [])])


__all__ = ["ORDERS", "PLACES", "SLOT", "STAGES", "events", "missing", "needs_check", "place_list", "stages"]
