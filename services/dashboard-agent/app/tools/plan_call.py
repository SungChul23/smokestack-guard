"""도구 실행: 도구 이름 + 칸 → 범위 해석 → 기간 해석 → SQL 조회.

부르는 곳은 둘이다.
- 카드(/agent/card): 카탈로그(app/catalog/cards.json)를 app/tools/catalog.py가 먼저 검사하고 도구와 칸을 정해 run_tool을 부른다.
- 자유 입력(/agent/ask): 모델이 고른 도구를 app/chat.py가 run_tool로 부른다.
여기서는 도구가 받는 칸만 다시 확인하고(모르는 칸은 거절), 범위(scope)를 굴뚝·사업장·지역·즐겨찾기·전국으로 해석한다.
이름이 모호하면 needs_input으로 후보를 돌려준다(화면이 고르게 하고 target을 넣어 다시 보낸다).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from app.site_names import decide, near, parse
from app.tools import queries as q
from app.tools import queries_ml as qml
from app.tools import queries_more as qm
from app.tools import report as rp
from app.tools import report_range as rr
from app.tools import report_snapshot as rs
from app.tools.core import (
    ALL_ITEMS,
    ITEM_LABEL,
    ITEMS,
    SLOT,
    Db,
    Meta,
    Period,
    PeriodError,
    Scope,
    ToolResult,
    col,
    find_sites,
    latest_as_of,
    resolve_period,
    site_screen_codes,
    stack_key_of,
    unit_of,
)

SCOPE_KEYS = {"scope", "target", "name", "region", "ids"}  # ids: 앞 단계 결과의 사업장·굴뚝(코드가 넣는다, 12-09)


@dataclass
class Ctx:
    db: Db
    now: datetime
    favorites: list[str] = field(default_factory=list)  # 사이트 id 또는 stack_key(app.user_favorite.target)
    recent: list[str] = field(default_factory=list)  # 이 대화에 나온 사업장 id(오래된 것부터). 이름 후보가 여럿일 때 고르는 데 쓴다(12-06 결정 (가))


class PlanError(ValueError):
    """계획이 잘못됐다(모르는 카드·칸). 사용자에게 보일 문장을 담는다."""


# ── 범위 해석 ─────────────────────────────────────────────────
# '3호'·'3호 굴뚝'도 번호다. 법령 표기 '제3호'는 번호가 아니므로 '제' 뒤는 뺀다(이름 905개에 숫자+호는 없다: 대호·금호·삼호처럼 호 앞이 글자다).
_N = r"(\d{1,3}(?:-\d{1,2})?)"  # 겹치는 번호는 화면처럼 '15-2'(core.site_screen_codes)
_COUNT_AFTER = r"(?!\d|\s*(?:개|곳|기|대|군데))"  # '굴뚝 5개'·'굴뚝 3곳'의 숫자는 개수다(12-07: '굴뚝 개수가 5개 이상')
_CODE = re.compile(_N + r"\s*번\s*굴뚝|굴뚝\s*" + _N + _COUNT_AFTER + r"|" + _N + r"\s*호기|" + _N + r"\s*번|(?<!제)(?<!\d)" + _N + r"\s*호(?:\s*굴뚝)?(?![가-힣])")


_BARE_TAIL = re.compile(r"^(.*\S)\s+" + _N + r"$")  # 끝에 띄어 쓴 번호만: 이름으로 못 찾을 때만 쓴다


def split_name_code(text: str) -> tuple[str, str | None]:
    """'S-OIL 온산공장 59번 굴뚝' → ('S-OIL 온산공장', '59')."""
    m = _CODE.search(text)
    if not m:
        return text.strip(), None
    code = next(g for g in m.groups() if g)
    return (text[: m.start()] + " " + text[m.end():]).strip(), code


def _site_option(s: dict) -> dict:
    region = " ".join(x for x in (s["region_sido"], s["region_sigungu"]) if x)
    return {"id": s["site_id"], "label": f"{s['display_name']}" + (f" ({region})" if region else "")}


def _needs(tool: str, slot: str, message: str, options: list[dict]) -> ToolResult:
    return ToolResult(tool, "needs_input", needs={"slot": slot, "message": message, "options": options})


def _favorite_site_ids(db: Db, favorites: list[str]) -> list[str]:
    sites = {f for f in favorites if "|" not in f}
    keys = [f for f in favorites if "|" in f]
    if keys:
        rows = db.query("SELECT DISTINCT site_id FROM ref.v_stack WHERE stack_key = ANY(%s) AND site_id IS NOT NULL", [keys])
        sites |= {r["site_id"] for r in rows}
    return sorted(sites)


def _short(text: str, n: int = 30) -> str:
    """입력을 되돌려 보일 때 길이 제한(12-04 점검: 300자 이름이 그대로 화면에)."""
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[: n - 1] + "…"


MULTI_SITE_TOOLS = frozenset({"site_view"})  # 사업장 하나가 기본이지만 여러 사업장도 받는 도구(12-06 결정: 여러 사업장 굴뚝들을 한 표로)


def resolve_scope(ctx: Ctx, args: dict, tool: str, *, want: str) -> Scope | ToolResult:
    """want: stack(굴뚝 하나가 꼭 필요) | site(사업장 하나) | any(전국·지역·즐겨찾기 포함)"""
    kind = str(args.get("scope") or "")
    db = ctx.db
    ids = args.get("ids")
    if isinstance(ids, dict) and (ids.get("sites") or ids.get("stacks")):  # 앞 단계 결과 전체를 대상으로(12-09: 모아서 → 다음 도구)
        label = str(ids.get("label") or "앞 결과")
        if ids.get("sites"):
            return Scope("sites", label, site_ids=[str(x) for x in ids["sites"]])
        return Scope("stacks", label, stack_keys=[str(x) for x in ids["stacks"]])
    target = args.get("target")
    if kind in ("stack_selected", "stack_named", "site_selected", "site_named", "") and target:
        # 화면이 고른 대상, 또는 카드로 후보 중 하나를 고른 뒤 다시 보낸 대상(식별자)
        t = str(target)
        if ":" in t and kind == "site_selected" and want != "stack":  # 사업장 범위에 굴뚝 id가 온 경우(꼬리물기·후보): 그 굴뚝의 사업장으로(12-04 점검: 500)
            t = t.split(":", 1)[0]
        if ":" in t:
            sid, code = t.split(":", 1)
            key = stack_key_of(db, sid, code)
            if key is None:
                name = _site_name(db, sid)
                if name:  # 사업장은 있는데 번호가 없다: 막다른 안내 대신 그 사업장의 굴뚝 후보(12-04 점검)
                    return _stack_options(db, tool, sid, name, site_screen_codes(db, sid), f"{name}에 {code}번 굴뚝이 없습니다. 굴뚝을 골라 주십시오.")
                return ToolResult(tool, "error", notices=["선택한 굴뚝을 찾을 수 없습니다. 다시 선택해 주십시오."])
            return Scope("stack", f"{_site_name(db, sid)} 굴뚝 {code}", stack_key=key)
        name = _site_name(db, t)
        if not name:
            return ToolResult(tool, "error", notices=["선택한 사업장을 찾을 수 없습니다. 다시 선택해 주십시오."])
        if want == "stack":
            return _stack_of_site(db, tool, t, name, None)
        return Scope("site", name, site_ids=[t])
    if kind in ("stack_selected", "site_selected"):
        return ToolResult(tool, "error", notices=["지도에서 굴뚝(또는 사업장)을 먼저 선택해 주십시오."])
    if kind == "sites_named" and (want == "any" or tool in MULTI_SITE_TOOLS):  # '모든 하이닉스'·'포스코 전부': 이름이 맞는 사업장 전부(12-10: 말없이 40곳에서 자르지 않는다)
        raw = str(args.get("name") or "").replace("(사업장)", "").strip()
        name, _code = split_name_code(raw)
        found = find_sites(db, name, limit=2000) if name else []
        if not found:
            return ToolResult(tool, "error", notices=[f"'{_short(name or raw)}'에 맞는 사업장을 찾지 못했습니다. 이름의 일부만 입력해도 찾습니다."])
        return Scope("sites", f"'{_short(name)}' 사업장 {len(found)}곳", site_ids=[s["site_id"] for s in found])
    if kind == "sites_named":
        kind = "site_named"  # 사업장 하나가 필요한 도구: 보통 이름처럼(여럿이면 후보)
    if kind in ("stack_named", "site_named"):
        raw = str(args.get("name") or "").replace("(사업장)", "").strip()  # 맥락의 사업장 표시('○○(사업장)')를 그대로 쓴 경우
        if not raw:
            return ToolResult(tool, "error", notices=["이름을 입력해 주십시오."])
        name, code = split_name_code(raw)
        if not code:
            name = re.sub(r"\s*굴뚝들?\s*$", "", name) or name  # '사아정유 굴뚝'(번호 없이): 굴뚝은 사업장 이름이 아니다(12-05)
        found = find_sites(db, name, limit=8)
        if not found and not code:  # '가나에너지 1'(번·굴뚝 없이 끝에 번호만): 이름 전체로 못 찾을 때만 끝 숫자를 굴뚝 번호로(12-05 Haiku)
            m = _BARE_TAIL.match(name)
            if m and (alt := find_sites(db, m.group(1), limit=8)):
                name, code, found = m.group(1), m.group(2), alt
        exact = [s for s in found if s["match_rank"] == 0]
        pick = exact if len(exact) == 1 else (found if len(found) == 1 else None)
        if pick is None and found:  # 후보 여럿: 대화에 나온 곳이 하나면 그것, 아니면 대화·즐겨찾기를 앞에(12-06 결정 (가))
            names = {s["site_id"]: parse(s["site_id"], s["display_name"], s.get("region_sido") or "", s.get("region_sigungu") or "") for s in found}
            chosen, order = decide([s["site_id"] for s in found], [str(x) for x in ctx.recent], _favorite_site_ids(db, ctx.favorites) if ctx.favorites else [], name, names)
            by_id = {s["site_id"]: s for s in found}
            found = [by_id[i] for i in order]
            pick = [by_id[chosen]] if chosen else None
        if pick is None:
            if not found:
                maybe = _near_known(db, ctx, name)
                if maybe:
                    return _needs(tool, "target", f"'{_short(name)}'에 맞는 사업장을 찾지 못했습니다. 혹시 이 사업장입니까?", [_site_option(s) for s in maybe])
                return ToolResult(tool, "error", notices=[f"'{_short(name)}'에 맞는 사업장을 찾지 못했습니다. 이름의 일부만 입력해도 찾습니다."])
            return _needs(tool, "target", "어느 사업장입니까?", [_site_option(s) for s in found])
        s = pick[0]
        if want == "stack" or kind == "stack_named":
            return _stack_of_site(db, tool, s["site_id"], s["display_name"], code, s["stack_codes"])
        return Scope("site", s["display_name"], site_ids=[s["site_id"]])
    if want != "any":
        return ToolResult(tool, "error", notices=["이 카드는 굴뚝(또는 사업장) 하나를 정해야 합니다."])
    if kind == "favorites":
        ids = _favorite_site_ids(db, ctx.favorites)
        if not ids:
            return ToolResult(tool, "empty", notices=["즐겨찾기한 사업장이 없습니다. 지도에서 사업장을 즐겨찾기에 추가해 주십시오."])
        return Scope("sites", "내 즐겨찾기", site_ids=ids)
    if kind == "region":
        region = str(args.get("region") or "").strip()
        if not region:
            return ToolResult(tool, "error", notices=["지역을 입력해 주십시오."])
        sc = Scope("region", region, region=region)
        where, sp = sc.sql()  # 지역 조건(별칭 적용: 충북 → 충청북도, '경기 이천' → 경기 + 이천)
        n = db.query(f"SELECT count(*) AS n FROM ref.site si WHERE {where}", sp)[0]["n"]
        if not n:
            words = region.split()
            if len(words) >= 2:  # 시·도와 시·군·구가 어긋남('강원도 이천시', 12-07 운영): 시·군·구가 있는 시·도를 알려 준다
                rest = " ".join(words[1:])
                at = db.query("SELECT DISTINCT si.region_sido AS sido, si.region_sigungu AS sgg FROM ref.site si WHERE si.region_sigungu LIKE %s ORDER BY 1 LIMIT 3", [f"{rest}%"])
                if at:
                    where_ = ", ".join(f"{x['sgg']}({x['sido']})" for x in at)
                    return ToolResult(tool, "error", notices=[f"'{_short(region)}' 지역은 없습니다. {where_}에 있습니다. 시·군·구 이름만으로 물어보셔도 됩니다."])
            return ToolResult(tool, "error", notices=[f"'{_short(region)}' 지역의 사업장을 찾지 못했습니다. 이 자료에 그 지역의 굴뚝이 없거나 지역 이름이 다릅니다. 거리로 가까운 곳을 찾지는 못하며, 시·도처럼 더 넓은 지역으로는 볼 수 있습니다."])
        return sc
    if kind == "national":
        return Scope("national", "전국")
    return ToolResult(tool, "error", notices=["범위를 정해 주십시오."])


def _near_known(db: Db, ctx: Ctx, name: str) -> list[dict]:
    """이름을 못 찾았을 때(오타): 이 대화·즐겨찾기 사업장하고만 자모로 견준 '혹시' 후보(최대 3, 고르지 않는다)."""
    ids = list(dict.fromkeys([*(str(x) for x in ctx.recent), *(_favorite_site_ids(db, ctx.favorites) if ctx.favorites else [])]))
    if not ids:
        return []
    rows = db.query(
        """SELECT si.site_id, si.display_name, si.region_sido, si.region_sigungu,
                  (SELECT array_agg(s.stack_code ORDER BY s.stack_code) FROM ref.v_stack s WHERE s.site_id = si.site_id) AS stack_codes, 1 AS match_rank
           FROM ref.site si WHERE si.site_id = ANY(%s)""", [ids])
    by_id = {r["site_id"]: r for r in rows}
    hits = near(name, [parse(r["site_id"], r["display_name"], r["region_sido"] or "", r["region_sigungu"] or "") for r in rows])
    return [by_id[h.site_id] for h in hits[:3]]


def _site_name(db: Db, site_id: str) -> str:
    rows = db.query("SELECT display_name FROM ref.site WHERE site_id = %s", [site_id])
    return rows[0]["display_name"] if rows else ""


MAX_STACK_OPTIONS = 10  # 후보 버튼 상한(12-04 점검: 굴뚝이 많은 사업장은 버튼이 화면을 채웠다)


def _stack_options(db: Db, tool: str, site_id: str, name: str, pairs: list[tuple[str, str]], lead: str) -> ToolResult:
    """사업장의 굴뚝 후보. 많으면 지금 비율이 높은 순 상위 MAX_STACK_OPTIONS개만, 번호로 바로 묻는 법을 함께 알린다."""
    if len(pairs) > MAX_STACK_OPTIONS:
        ratio = {r["stack_key"]: r["ratio_pct"] for r in db.query(
            """SELECT DISTINCT ON (stack_key) stack_key, ratio_pct FROM obs.measurement_30m
               WHERE stack_key = ANY(%s) AND measured_at >= (SELECT max(measured_at) FROM obs.measurement_30m) - interval '2 hours'
               ORDER BY stack_key, measured_at DESC""", [[k for _, k in pairs]])}
        def natural(code: str) -> tuple:  # '2' < '10' < '15-2'
            return tuple(int(x) if x.isdigit() else x for x in code.replace("-", " ").split())

        top = sorted(pairs, key=lambda p: (ratio.get(p[1]) is None, -(ratio.get(p[1]) or 0), natural(p[0])))[:MAX_STACK_OPTIONS]
        lead = (f"{lead} 굴뚝이 {len(pairs)}개라 지금 비율이 높은 {len(top)}개만 보여 드립니다. "
                f"다른 굴뚝은 번호로 물어 주십시오(예: '{name} {pairs[0][0]}번').")
        pairs = top
    return _needs(tool, "target", lead, [{"id": f"{site_id}:{c}", "label": f"굴뚝 {c}"} for c, _ in pairs])


def _stack_of_site(db: Db, tool: str, site_id: str, name: str, code: str | None, codes: list[str] | None = None) -> Scope | ToolResult:
    pairs = site_screen_codes(db, site_id)  # 화면과 같은 번호(겹치면 '-2'). 넘겨받은 목록은 원래 번호라 겹침을 구분하지 못한다
    codes = [c for c, _ in pairs]
    if code is None:
        if len(codes) == 1:
            code = codes[0]
        elif not codes:
            return ToolResult(tool, "error", notices=[f"{name}에 연결된 굴뚝이 없습니다."])
        else:
            return _stack_options(db, tool, site_id, name, pairs, f"{name}의 어느 굴뚝입니까?")
    twins = [c for c in codes if c == code or c.startswith(f"{code}-")]
    if len(twins) > 1 and "-" not in code:  # 같은 번호가 둘 이상(운영 4곳): 짐작하지 않고 고르게 한다. 정식 이름(맥락의 '굴뚝 1')은 대화 쪽이 id로 먼저 잇는다
        return _needs(tool, "target", f"{name}에는 {code}번 굴뚝이 {len(twins)}개 있습니다. 어느 굴뚝입니까?", [{"id": f"{site_id}:{c}", "label": f"굴뚝 {c}"} for c in twins])
    key = stack_key_of(db, site_id, code)
    if key is None:
        return _stack_options(db, tool, site_id, name, pairs, f"{name}에 {code}번 굴뚝이 없습니다. 굴뚝 번호를 선택해 주십시오.")
    return Scope("stack", f"{name} 굴뚝 {code}", stack_key=key)


# ── 카드별 호출 ───────────────────────────────────────────────
def _item(args: dict) -> str:
    """실측 물질(7종, 12-10). 먼지는 dust로도 받는다. AI 예측은 _card_decision·_card_forecast가 2종만 받는다."""
    item = POLLUTANT_CODE.get(str(args.get("pollutant") or "nox"), str(args.get("pollutant") or "nox"))
    if item not in ALL_ITEMS:
        raise PlanError(f"지금 조회할 수 있는 물질은 {', '.join(ITEM_LABEL[i] for i in ALL_ITEMS)}입니다.")
    return item


RANGE_KEYS = ("date_from", "date_to", "time_from", "time_to")
WHEN_KEYS = ("period", "date", *RANGE_KEYS, "at_time", "last_hours")


def _period(ctx: Ctx, args: dict, default: str, key: str = "period", date_key: str = "date"):
    """기간. 세세한 날짜·시각 범위(date_from·date_to·time_from·time_to)를 말했을 때만 그 범위(최대 31일, 2026-12-05).
    at_time: 시각 하나('어제 오후 3시') = 그 시각의 30분 칸 하나. last_hours: 최신 칸까지 최근 몇 시간(12-10)."""
    if key == "period" and args.get("last_hours"):
        as_of = latest_as_of(ctx.db, ctx.now)
        n, end = int(args["last_hours"]), (as_of + SLOT if as_of else ctx.now)
        return Period("last_hours", f"최근 {n}시간({end - timedelta(hours=n):%m-%d %H:%M} ~ {end:%m-%d %H:%M})", end - timedelta(hours=n), end, n * 2)
    if key == "period" and args.get("at_time"):
        day = args.get("date_from") or args.get("date") or (ctx.now.date() - timedelta(days=1 if args.get("period") == "yesterday" else 0)).isoformat()
        p = rr.range_period(day, day, args["at_time"], "24:00", ctx.now, latest_as_of(ctx.db, ctx.now))
        return Period("at_time", f"{p.start:%Y-%m-%d %H:%M} 한 칸", p.start, p.start + SLOT, 1)
    if key == "period" and any(args.get(k) for k in RANGE_KEYS):
        base = ctx.now.date() - timedelta(days=1) if args.get("period") == "yesterday" else ctx.now.date()  # '어제 12시'(12-07 측정: 오늘 12시로 찾아 '아직 자료가 없는 시각')
        day = args.get("date_from") or args.get("date") or base.isoformat()
        return rr.range_period(day, args.get("date_to") or day, args.get("time_from"), args.get("time_to"), ctx.now, latest_as_of(ctx.db, ctx.now))
    return resolve_period(str(args.get(key) or default), ctx.now, latest_as_of(ctx.db, ctx.now), args.get(date_key))


def _day_before(p: Period) -> Period:
    """같은 길이의 창을 하루 앞으로('어제 같은 시각', '어제 이 시각까지')."""
    d = timedelta(days=1)
    label = f"하루 전 같은 시각({p.start - d:%m-%d %H:%M}{'' if p.slots <= 1 else f' ~ {p.end - d:%m-%d %H:%M}'})"
    return Period("same_time_yesterday", label, p.start - d, p.end - d, p.slots)


def _asof(ctx: Ctx) -> datetime | None:
    return latest_as_of(ctx.db, ctx.now)


def _card_attention(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    cond = str(a.get("condition") or "exceed")
    if cond not in ("exceed", "near"):  # 경고·주의 같은 단계는 AI 판정(forecast)이다(spec 324)
        raise PlanError("이 목록은 측정값 기준(초과·근접)만 봅니다. 주의·경고 같은 판정 단계는 '곧 넘을 곳(AI 판정)'에서 볼 수 있습니다.")
    return q.list_by_condition(ctx.db, scope, _item(a), _period(ctx, a, "today"), cond, float(a.get("threshold") or 90), _asof(ctx))


def _card_value(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    measure = str(a.get("measure") or "last")
    period = _period(ctx, a, "latest")
    if period.id == "latest" and measure != "last":  # '최근 값'의 창(24시간)에서 최댓값·평균: 기간 이름을 '최근 24시간'으로(12-07 감중: 최댓값을 '가장 최근 값'이라 말함)
        period = resolve_period("h24", ctx.now, _asof(ctx))
    return q.stack_value(ctx.db, scope, _item(a), period, measure, _asof(ctx))


def _card_rank(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    # 기본은 기준 대비 % 순(12-07 결정): 허용기준이 굴뚝마다 달라 ppm 순은 위험 순서와 거꾸로일 수 있다
    # (운영: '울산 지금 가장 높은 굴뚝' 1위가 85 ppm·81%, 같은 때 128% 초과 굴뚝은 아래). ppm 순은 metric=value를 말했을 때만
    metric = "value" if a.get("metric") == "value" else "ratio"
    period = _period(ctx, a, "yesterday")
    measure = "last" if period.id == "latest" else str(a.get("measure") or "max")  # '지금 가장 높은 곳'은 굴뚝마다 지금 값으로(12-07 재시험: 최댓값 174 ppm인데 지금 값은 103 ppm)
    return q.rank_stacks(ctx.db, scope, _item(a), period, measure, metric, str(a.get("direction") or "high"), int(a.get("top_n") or 5), _asof(ctx))


def _card_site_view(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.site_stacks(ctx.db, scope, _item(a), _period(ctx, a, "yesterday"), str(a.get("measure") or "mean"), _asof(ctx))


def _card_gaps(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.gap_runs(ctx.db, scope, _item(a), _period(ctx, a, "yesterday"), _asof(ctx))


def _card_reception(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.reception(ctx.db, scope, _item(a), _period(ctx, a, "today"), str(a.get("view") or "missing"), _asof(ctx))


def _card_trend(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    if scope.kind == "site" and scope.site_ids and len(site_screen_codes(ctx.db, scope.site_ids[0])) == 1:  # 굴뚝 하나뿐인 사업장은 그 굴뚝 추이(대상 기록도 굴뚝으로)
        one = _stack_of_site(ctx.db, "trend", scope.site_ids[0], scope.label, None)
        if isinstance(one, ToolResult):
            return one
        scope = one
    return q.trend(ctx.db, scope, _item(a), _period(ctx, a, "h24"), str(a.get("grain") or "hour"), _asof(ctx))


def _card_last_ok(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    if a.get("view") == "first":  # 자료가 언제부터 있나(2026-12-05)
        return q.first_seen(ctx.db, scope, _item(a), _asof(ctx))
    return q.last_ok(ctx.db, scope, _item(a), _asof(ctx))


def _card_limit_status(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """기준 대비 현황(12-06). '밤사이 새로'(look=new + since)는 밤사이 카드와 같은 창을 쓴다."""
    from app.tools.queries_limit import limit_status

    look = str(a.get("look") or "") or None
    as_of = _asof(ctx)
    if look == "new" and (a.get("since") or not (a.get("period") or a.get("date_from"))):
        since = str(a.get("since") or "evening")
        if since not in qm.SINCE:
            raise PlanError("기준 시점을 다시 선택해 주십시오.")
        start, end = qm.overnight_window(since, ctx.now, as_of)
        period = Period("range", f"{start:%m-%d %H:%M} ~ {end:%m-%d %H:%M}", start, end, max(int((end - start) / SLOT), 0))
    elif look == "now":  # '지금 넘은 곳'은 기간 말과 상관없이 가장 최근 한 칸(12-07 재시험: period=today와 함께 와서 03:30 값까지 '지금 초과' 17곳)
        period = resolve_period("latest", ctx.now, as_of)
    else:
        period = _period(ctx, a, "today")
    cond = str(a.get("condition") or "exceed")
    if cond not in ("exceed", "near"):
        raise PlanError("이 목록은 측정값 기준(초과·근접)만 봅니다. 주의·경고 같은 판정 단계는 '곧 넘을 곳(AI 판정)'에서 볼 수 있습니다.")
    return limit_status(ctx.db, scope, _item(a), period, look, cond, float(a["threshold"]) if a.get("threshold") else None, as_of, at_least=bool(a.get("at_least")),
                        grade=str(a["grade"]) if a.get("grade") else None, or_above=bool(a.get("or_above")))


def _card_empty_cells(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    from app.tools.queries_empty import empty_cells

    return empty_cells(ctx.db, scope, _item(a), _period(ctx, a, "today"), str(a.get("focus") or "empty"), _asof(ctx), top_n=a.get("top_n"))


def _card_why_now(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """'왜 지금 초과로 나와?'(12-07): 판단 근거(최근 값·기준·언제부터·직전 빈 구간). 고정 계획에서만 부른다."""
    from app.tools.queries_why import why_now

    return why_now(ctx.db, scope, _item(a), ctx.now, _asof(ctx))


def _card_surge(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """급등(12-07): 최근 N시간(기본 3, 최대 24)."""
    from app.tools.queries_surge import surge

    stage_of = None
    if a.get("grade"):  # 지금 그 단계인 굴뚝 중 급등한 곳(12-10): 단계는 다른 '지금 단계'와 같은 계산(재는 물질 중 가장 높은 단계)
        from app.tools.queries_facts import stack_stages

        stage_of = {r["stack_key"]: r["stage"] for r in stack_stages(ctx.db, scope, list(ALL_ITEMS), _period(ctx, {}, "latest"), peak=False)}
    return surge(ctx.db, scope, _item(a), a.get("hours"), ctx.now, _asof(ctx), now_stage=stage_of, grade=a.get("grade"), or_above=bool(a.get("or_above")), top_n=a.get("top_n"), still=bool(a.get("still")))


def _card_compose(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """조립 조회(12-09, app/tools/compose.py): 기존 함수가 없는 조합(지역·사업장별 묶기, 지역 추이, 물질 여럿, 변화 등)."""
    from app.tools.compose import ComposeError, compose

    items = [i for i in (a.get("items") or []) if i in ALL_ITEMS] or [POLLUTANT_CODE.get(str(a.get("pollutant") or "nox"), str(a.get("pollutant") or "nox"))]
    if any(i not in ALL_ITEMS for i in items):
        raise PlanError(f"지금 조회할 수 있는 물질은 {', '.join(ITEM_LABEL[i] for i in ALL_ITEMS)}입니다.")
    agg = str(a.get("agg") or "latest")
    period = _period(ctx, a, "latest" if agg == "latest" else ("h24" if agg == "series" else "today"))
    by = a.get("by") or []
    kw = {"metric": str(a.get("metric") or "ratio"), "agg": agg, "by": [by] if isinstance(by, str) else list(by), "grade": a.get("grade") or None,
          "or_above": bool(a.get("or_above")), "at_least": a.get("at_least"), "below": a.get("below"), "empty_reason": a.get("empty_reason") or None,
          "sort": str(a.get("sort") or "high"), "top_n": a.get("top_n"), "limit_scale": a.get("limit_scale"), "peaks": bool(a.get("peaks")), "per_stack": bool(a.get("per_stack")), "every": bool(a.get("wide"))}
    try:
        res = compose(ctx.db, scope, items, period, _asof(ctx), **kw)
        if a.get("wide"):  # 물질을 나란히 놓은 흐름
            from app.tools.compose import by_item

            return by_item(res)
        if a.get("with_stages"):
            from app.tools.queries_facts import stage_counts

            res.summary["stage_counts"] = stage_counts(ctx.db, scope, items, period)
        pb = str(a.get("period_b") or "")
        if not pb:
            return res
        if pb == "yesterday_same_time":  # '어제 같은 시각'(12-09): 같은 길이의 창을 하루 앞으로
            period_b = _day_before(period)
        else:
            period_b = _period(ctx, {"period": pb}, pb)
        if kw["metric"] != "grade":  # 비교 쪽은 거르기·상위 N 없이 모두(이번에 고른 곳이 그때 상위가 아니어도 값을 찾게)
            kw.update(top_n=None, every=True)
        return compare_results(res, compose(ctx.db, scope, items, period_b, _asof(ctx), **kw), period_b)
    except ComposeError as e:
        raise PlanError(str(e)) from e


def compare_results(a: ToolResult, b: ToolResult, period_b: Period) -> ToolResult:
    """같은 조립 조회를 두 기간으로(12-09 묶음 시점 비교): 묶음마다 이번 값·비교 기간 값·차이. 묶음이 없으면 행 수(목록 길이)를 견준다."""
    keys = [c["key"] for c in a.columns if c["key"][:1] == "g" and c["key"][1:].isdigit()]
    b_by = {tuple(r.get(k) for k in keys): r for r in b.rows}
    rows = []
    for r in a.rows:
        o = b_by.get(tuple(r.get(k) for k in keys))
        vb = None if o is None else o.get("v")
        rows.append({**r, "v_b": vb, "dv": None if (vb is None or not isinstance(r.get("v"), (int, float))) else round(float(r["v"]) - float(vb), 2)})
    s = {**a.summary, "compare": {"label_b": period_b.label, "n_a": len(a.rows), "n_b": len(b.rows), "n_matched_a": a.summary.get("n_matched"), "n_matched_b": b.summary.get("n_matched")}}
    cols = list(a.columns)
    if any("v" == c["key"] for c in cols):
        vcol = next(c for c in cols if c["key"] == "v")
        cols += [col("v_b", f"{vcol['label']} — {period_b.label}", vcol.get("unit")), col("dv", "차이", vcol.get("unit"))]
    out = ToolResult(a.tool, a.status if a.rows or b.rows else "empty", f"{a.title} · {period_b.label}과 비교", cols, rows, s, a.meta, notices=list(a.notices))
    return out


def _card_now_status(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """굴뚝·사업장 하나의 지금 상태(12-10): 재는 물질마다 최신 값·기준 대비·단계·측정 상태."""
    from app.tools.queries_facts import stage_counts
    from app.tools.queries_status import now_status

    items = [_item(a)] if a.get("pollutant") else list(ALL_ITEMS)
    res = now_status(ctx.db, scope, items, _asof(ctx))
    if res.status == "ok" and res.summary["n_stacks"] > 1:
        res.summary["stage_counts"] = stage_counts(ctx.db, scope, items, _period(ctx, {}, "latest"))
    return res


def _card_place_counts(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    from app.tools.queries_status import place_counts

    return place_counts(ctx.db, scope)


def _fact_period(ctx: Ctx, a: dict) -> Period:
    p = _period(ctx, a, "today")
    return _day_before(p) if a.get("day_before") else p


def _fact_items(a: dict) -> list[str]:
    return [i for i in (a.get("items") or []) if i in ALL_ITEMS] or ([_item(a)] if a.get("pollutant") else list(ALL_ITEMS))


def _card_events(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """발생(12-10): 조건에 든 적이 몇 번·몇 칸·얼마나 오래."""
    from app.tools import queries_facts as qf

    return qf.events(ctx.db, scope, _fact_items(a), _fact_period(ctx, a), _asof(ctx), grade=a.get("grade") or None, or_above=bool(a.get("or_above")), at_least=a.get("at_least"),
                     below=a.get("below"), by=str(a.get("by") or "stack"), order=str(a.get("order") or "times"), top_n=a.get("top_n"))


def _card_missing(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """끊김(12-10): 끊긴 횟수·빈 칸 수·비율·가장 긴 구간."""
    from app.tools import queries_facts as qf

    return qf.missing(ctx.db, scope, _fact_items(a), _fact_period(ctx, a), _asof(ctx), reason=a.get("empty_reason") or None, by=str(a.get("by") or "stack"),
                      order=str(a.get("order") or "total"), top_n=a.get("top_n"))


def _card_stages(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """굴뚝 단계(12-10): 단계별 수와 두 시점 비교, 정상·값 없음·'몇 % 미만이던' 굴뚝 목록."""
    from app.tools import queries_facts as qf

    period = _period(ctx, a, "latest")
    pb = str(a.get("period_b") or "")
    if pb == "yesterday_same_time":
        period_b = _day_before(period)
    else:
        period_b = _period(ctx, {"period": pb}, pb) if pb else None
    return qf.stages(ctx.db, scope, _fact_items(a), period, _asof(ctx), by=str(a.get("by") or ""), stage=a.get("grade") or None, or_above=bool(a.get("or_above")), below=a.get("below"), period_b=period_b,
                     sort=str(a.get("sort") or "high"), top_n=a.get("top_n"))


def _card_needs_check(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """확인 요망(12-10 결정): 실측 위험 이상 + AI 사전 예측."""
    from app.tools import queries_facts as qf

    return qf.needs_check(ctx.db, scope, _fact_items(a), _period(ctx, {}, "latest"), _asof(ctx))


def _card_place_list(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    from app.tools import queries_facts as qf

    return qf.place_list(ctx.db, scope, a.get("min_stacks"))


def _card_screen(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """화면과 같은 묶음(12-08 C-2): 우선 확인 5곳·경고 목록·상승 추세 알림. 물질은 화면처럼 NOx·SOx 중 큰 값."""
    from app.tools.queries_screen import screen

    return screen(ctx.db, scope, str(a.get("show") or "top5"), _asof(ctx))


def _card_hour_pattern(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.hour_pattern(ctx.db, scope, _item(a), _period(ctx, a, "week"), _asof(ctx))


def _card_margin(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    r = q.stack_value(ctx.db, scope, _item(a), _period(ctx, a, "latest"), "last", _asof(ctx))
    r.tool = "margin"
    if r.status == "ok" and r.summary.get("ratio_pct") is not None:
        ratio, limit, value = r.summary["ratio_pct"], r.summary.get("limit_value"), r.summary["value"]
        r.summary.update(margin_pct=round(100 - ratio, 1), margin_ppm=round(limit - value, 2) if limit is not None else None)
    return r


def _card_stack_summary(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """한 굴뚝의 현재값·오늘 최고·어제 평균·자료 상태를 한 표로."""
    item = _item(a)
    as_of = _asof(ctx)
    now_r = q.stack_value(ctx.db, scope, item, resolve_period("latest", ctx.now, as_of), "last", as_of)
    today_max = q.stack_value(ctx.db, scope, item, resolve_period("today", ctx.now, as_of), "peak_time", as_of)  # 최고값과 그 시각(같은 값이 여럿이면 처음 시각, 12-07)
    yday_mean = q.stack_value(ctx.db, scope, item, resolve_period("yesterday", ctx.now, as_of), "mean", as_of)
    rows = []
    for label, r, extra in (("지금 값", now_r, "at"), ("오늘 최고", today_max, "at"), ("어제 평균", yday_mean, None)):
        s = r.summary
        rows.append({"label": label, "value": s.get("value"), "ratio_pct": s.get("ratio_pct"), "n_used": s.get("n_used"), "n_excluded": s.get("n_excluded"), "n_missing": s.get("n_missing"), "at": s.get(extra) if extra else None})
    out = ToolResult(
        "stack_summary", "ok" if any(r.status == "ok" for r in (now_r, today_max, yday_mean)) else "empty", scope.label + f" {ITEM_LABEL[item]} 한 장 요약",
        [col("label", "구분"), col("value", "값", unit_of(item)), col("ratio_pct", "기준 대비", "%"), col("n_used", "사용"), col("n_excluded", "제외"), col("n_missing", "행 없음"), col("at", "시각")],
        rows, {"limit_value": now_r.summary.get("limit_value")}, now_r.meta,
    )
    out.meta.period_label = "지금 · 오늘 · 어제"
    return out


def _card_site_info(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.site_info(ctx.db, scope)


def _card_find(ctx: Ctx, a: dict, _scope: Scope | None) -> ToolResult:
    query = str(a.get("query") or "")
    name, _code = split_name_code(query)  # "현대석회 1번 굴뚝"처럼 번호가 붙어 있어도 사업장 이름으로 찾는다
    return q.find(ctx.db, name or query)


def _card_status_help(ctx: Ctx, a: dict, _scope: Scope | None) -> ToolResult:
    return q.status_help(ctx.db)


def _card_signal(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    min_stacks = a.get("min_stacks")
    group_by = str(a.get("group_by") or "status")
    if min_stacks and group_by not in ("site", "stack"):  # 굴뚝 수 조건은 사업장 단위(12-07)
        group_by = "site"
    return q.signal(ctx.db, scope, _item(a), _period(ctx, a, "latest"), _asof(ctx), group_by=group_by, min_stacks=int(min_stacks) if min_stacks else None)


def _card_exceed_history(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.exceed_history(ctx.db, scope, _item(a), _period(ctx, a, "month"), _asof(ctx))


def _card_exceed_duration(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return q.exceed_duration(ctx.db, scope, _item(a), _period(ctx, a, "today"), _asof(ctx))


def _card_excluded(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """상태 코드·값 없음 칸. 전국·지역도 된다(굴뚝별 칸 수 순, 2026-12-05)."""
    return q.excluded(ctx.db, scope, _item(a), _period(ctx, a, "yesterday"), _asof(ctx), status=a.get("status") or None, group_by=a.get("group_by") or None)


def _card_compare(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """비교: 기간끼리(굴뚝 하나의 두 기간) 또는 대상끼리(두 굴뚝의 같은 기간)."""
    item, as_of = _item(a), _asof(ctx)
    measure = str(a.get("measure") or "mean")
    if measure not in qm.CMP_MEASURES:
        raise PlanError(f"비교할 수 있는 집계는 {', '.join(qm.CMP_MEASURES.values())}입니다.")
    by = str(a.get("compare_by") or "period")
    if by == "period":
        pa, pb = _period(ctx, a, "yesterday", "period_a", "date_a"), _period(ctx, a, "today", "period_b", "date_b")
        return qm.compare_values(ctx.db, item, measure, (scope, pa), (scope, pb), as_of)
    if by != "target":
        raise PlanError("무엇을 비교할지 기간끼리 또는 대상끼리 중에서 골라 주십시오.")
    name_b = str(a.get("name_b") or "").strip()
    target_b = str(a.get("target_b") or "").strip()  # 두 번째 대상 후보에서 고른 것(시스템 칸: '사업장id:굴뚝번호' 또는 사업장id)
    if not name_b and not target_b:
        return ToolResult("compare", "error", notices=["비교할 대상 이름을 입력해 주십시오."])
    if target_b:
        sb = resolve_scope(ctx, {"scope": "stack_selected", "target": target_b}, "compare", want="stack")
    else:
        sb = resolve_scope(ctx, {"scope": "stack_named", "name": name_b}, "compare", want="stack")
    if isinstance(sb, ToolResult):
        if sb.status == "needs_input":  # 두 번째 대상도 후보를 고르게 한다(화면이 고른 값을 target_b 칸에 넣어 다시 보낸다, 2026-12-03)
            nd = sb.needs or {}
            return _needs("compare", "target_b", "비교할 두 번째 대상: " + str(nd.get("message") or "어느 굴뚝입니까?"), list(nd.get("options") or []))
        return sb
    p = _period(ctx, a, "yesterday")
    return qm.compare_values(ctx.db, item, measure, (scope, p), (sb, p), as_of)


def _card_overnight(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    since = str(a.get("since") or "evening")
    if since not in qm.SINCE:
        raise PlanError("기준 시점을 다시 선택해 주십시오.")
    as_of = _asof(ctx)
    start, end = qm.overnight_window(since, ctx.now, as_of)
    return qm.overnight(ctx.db, scope, _item(a), since, start, end, as_of)


def _card_region_compare(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return qm.region_compare(ctx.db, scope, _item(a), _period(ctx, a, "yesterday"), _asof(ctx))


def _card_device_suspect(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return qm.device_suspect(ctx.db, scope, _item(a), _period(ctx, a, "h24"), _asof(ctx))


# 리포트 종류 → 기간(spec 322 O-1·O-2): 종류가 기간을 정한다
REPORT_KINDS = {"daily": "yesterday", "today": "today", "weekly": "week", "monthly": "month", "last_month": "last_month"}


POLLUTANT_CODE = {"dust": "tsp"}  # 모델·카드의 이름 → 관측 DB 코드(먼지는 DB에서 tsp, 12-09 조회)


def report_pollutants(v: object) -> list[str] | None:
    """리포트 물질 칸(목록 또는 '·'·','로 이은 글) → DB 코드 최대 2개. 모르는 이름은 빼고, 3개 이상이면 되묻는다."""
    if not v:
        return None
    raw = v if isinstance(v, list) else re.split(r"[,·/ ]+", str(v))
    codes = [POLLUTANT_CODE.get(str(x).strip().lower(), str(x).strip().lower()) for x in raw if str(x).strip()]
    codes = list(dict.fromkeys(c for c in codes if c in ALL_ITEMS))
    if len(codes) > 2:
        raise PlanError("리포트 표에는 물질을 두 가지까지 넣을 수 있습니다. 두 가지를 골라 주십시오(다른 물질은 요약과 CSV에 들어갑니다).")
    return codes or None


def _card_report(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """운영 요약 리포트(결정 2026-12-01).
    - 큰 범위(전국·지역·즐겨찾기): 하루 단위 결과(일일 스냅샷)를 날짜별로 합친다. 시간대 조정은 받지 않는다. 진행 중인 '오늘'만 원자료로 바로 계산한다.
    - 굴뚝 하나·사업장 하나: 원자료를 바로 읽는다. '기간 지정'에서 시작·끝 시각(30분 단위)을 조정할 수 있다.
    - 특정 날짜(date): 그날 하루. 오늘·미래는 받지 않는다(오늘은 '오늘 현재까지')."""
    kind = str(a.get("kind") or "daily")
    if kind == "handover":
        return ToolResult("report", "unsupported", notices=["인수인계 정리는 아직 준비 중입니다. 일일·주간·월간 요약은 만들어 드릴 수 있습니다."])
    if kind not in (*REPORT_KINDS, "date", "range"):
        raise PlanError("만들 리포트의 종류를 다시 선택해 주십시오.")
    as_of, big = _asof(ctx), rr.is_big(scope)
    pol = report_pollutants(a.get("pollutants"))  # 12-09: 표에 넣을 물질(최대 2). 비우면 범위가 재는 물질로(3종 이상이면 NOx·SOx + 고르기 안내)
    timed = str(a.get("time_from") or "00:00") != "00:00" or str(a.get("time_to") or "24:00") != "24:00"
    if timed and (big or kind != "range"):
        return ToolResult("report", "error", notices=["시간대는 굴뚝 하나·사업장 하나의 '기간 지정'에서만 조정할 수 있습니다. 큰 범위는 하루 단위로 봅니다."])
    try:
        if kind == "date":
            if not a.get("date"):
                raise rr.RangeError("날짜를 정해 주십시오.")
            day = rr._day(a.get("date"), "날짜")
            if day >= ctx.now.date():
                raise rr.RangeError("특정 날짜는 하루가 끝난 날(어제까지)만 볼 수 있습니다. 오늘은 '오늘 현재까지'로 보십시오.")
            if scope.kind == "national":
                return rs.day_national(ctx.db, day, ctx.now, as_of) if not pol else rp.period_report(ctx.db, scope, resolve_period("date", ctx.now, as_of, day), as_of, pollutants=pol)
            period = resolve_period("date", ctx.now, as_of, day)
            return rr.merged_report(ctx.db, scope, period, ctx.now, as_of, pollutants=pol) if big else rp.period_report(ctx.db, scope, period, as_of, pollutants=pol)
        if kind == "range":
            period = rr.range_period(a.get("date_from"), a.get("date_to"), a.get("time_from"), a.get("time_to"), ctx.now, as_of)
            return rr.merged_report(ctx.db, scope, period, ctx.now, as_of, pollutants=pol) if big else rp.period_report(ctx.db, scope, period, as_of, pollutants=pol)
    except rr.RangeError as e:
        return ToolResult("report", "error", notices=[str(e)])
    period = resolve_period(REPORT_KINDS[kind], ctx.now, as_of)
    if not big or kind == "today":  # 굴뚝·사업장 하나, 그리고 진행 중인 오늘은 원자료로
        return rp.period_report(ctx.db, scope, period, as_of, pollutants=pol)
    if kind == "daily" and scope.kind == "national":  # 전국 일일은 일일 배치가 만든 스냅샷을 꺼낸다(없으면 만들어 저장)
        return rs.daily_national(ctx.db, ctx.now, as_of) if not pol else rp.period_report(ctx.db, scope, period, as_of, pollutants=pol)  # 다른 물질은 스냅샷 없이 원자료로
    return rr.merged_report(ctx.db, scope, period, ctx.now, as_of, pollutants=pol)


def _card_month_card(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return rp.month_card(ctx.db, scope, _item(a), _period(ctx, a, "month"), _asof(ctx))


def _card_complaint(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    return rp.complaint_sheet(ctx.db, scope, _item(a), _period(ctx, a, "yesterday"), _asof(ctx))


def _card_decision(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    """AI 판정 상태·근거 후보(spec 324). 물질을 말하지 않으면 NOx·SOx 둘 다."""
    item = str(a.get("pollutant") or "") or None
    if item and item not in ITEMS:
        return ToolResult("decision_status", "empty", notices=[f"AI 판정은 {', '.join(ITEM_LABEL[i] for i in ITEMS)}만 있습니다."])
    view = str(a.get("view") or "status")
    if view in ("history", "check"):  # 판정 이력·예측 대 실측(12-09, queries_ml_history)
        from app.tools import queries_ml_history as qh

        period = _period(ctx, a, "today")
        return qh.decision_history(ctx.db, scope, item, period) if view == "history" else qh.decision_check(ctx.db, scope, item, period, _asof(ctx))
    view = "cause" if view == "cause" else "status"
    return qml.decision_status(ctx.db, scope, item, view, _asof(ctx), now=ctx.now)


def _card_forecast(ctx: Ctx, a: dict, scope: Scope) -> ToolResult:
    if a.get("entry"):  # 자유 입력(반복형): 위험 진입을 예측한 곳만, 물질을 합친 목록 하나
        return qml.entry_list(ctx.db, scope, [_item(a)] if a.get("pollutant") in ITEMS else list(ITEMS), a.get("top_n"), _asof(ctx), now=ctx.now)
    if _item(a) not in ITEMS:
        return ToolResult("forecast", "empty", notices=[f"AI 예측은 {', '.join(ITEM_LABEL[i] for i in ITEMS)}만 있습니다."])
    return qml.forecast(ctx.db, scope, _item(a), int(a.get("top_n") or 10), _asof(ctx), now=ctx.now)


@dataclass(frozen=True)
class Handler:
    fn: Callable[..., ToolResult]
    want: str | None  # None: 범위가 필요 없다
    args: frozenset[str]


def _h(fn: Callable[..., ToolResult], want: str | None, *extra: str) -> Handler:
    return Handler(fn, want, frozenset(extra) | (SCOPE_KEYS if want else frozenset()))


HANDLERS: dict[str, Handler] = {
    "attention": _h(_card_attention, "any", "pollutant", "condition", "threshold", "period", "date", "date_from", "date_to", "time_from", "time_to"),
    "value": _h(_card_value, "stack", "pollutant", "period", "date", "measure", "date_from", "date_to", "time_from", "time_to"),
    "rank": _h(_card_rank, "any", "pollutant", "period", "date", "measure", "direction", "top_n", "metric", "date_from", "date_to", "time_from", "time_to"),
    "site_view": _h(_card_site_view, "site", "pollutant", "period", "measure", "date_from", "date_to", "time_from", "time_to"),
    "gaps": _h(_card_gaps, "stack", "pollutant", "period", "date"),
    "reception": _h(_card_reception, "any", "pollutant", "period", "view", "date_from", "date_to", "time_from", "time_to"),
    "trend": _h(_card_trend, "site", "pollutant", "period", "date", "grain", "date_from", "date_to", "time_from", "time_to"),
    "last_ok": _h(_card_last_ok, "stack", "pollutant", "view"),
    "limit_status": _h(_card_limit_status, "any", "pollutant", "period", "date", "look", "condition", "threshold", "since", "date_from", "date_to", "time_from", "time_to", "at_least", "grade", "or_above"),
    "empty_cells": _h(_card_empty_cells, "any", "pollutant", "period", "date", "focus", "top_n", "date_from", "date_to", "time_from", "time_to"),
    "surge": _h(_card_surge, "any", "pollutant", "hours", "grade", "or_above", "top_n", "still"),
    "hour_pattern": _h(_card_hour_pattern, "any", "pollutant", "period", "date", "date_from", "date_to", "time_from", "time_to"),
    "margin": _h(_card_margin, "stack", "pollutant", "period"),
    "stack_summary": _h(_card_stack_summary, "stack", "pollutant"),
    "site_info": _h(_card_site_info, "site"),
    "find": _h(_card_find, None, "query"),
    "status_help": _h(_card_status_help, None),
    # spec 324: AI 판정 결과(ml.decision). 실측 목록(attention)과 구분: 단계·진입 확률·판정 근거는 이 두 도구다
    "decision_status": _h(_card_decision, "site", "pollutant", "view", "period", "date", "date_from", "date_to"),
    "forecast": _h(_card_forecast, "any", "pollutant", "top_n", "entry"),
}


# 카드 전용 도구: 화면 카드로만 실행하고 모델이 고르는 도구 목록(llm_schema)에는 넣지 않는다.
# (목록에 넣으면 캐시된 프롬프트와 도구 선택 정확도가 바뀌어 평가를 다시 해야 한다. 자유 입력에 열 때 평가 후 옮긴다.)
CARD_ONLY: dict[str, Handler] = {
    "signal": _h(_card_signal, "any", "pollutant", "period", "date", "group_by", "min_stacks", "date_from", "date_to", "time_from", "time_to"),
    "exceed_history": _h(_card_exceed_history, "any", "pollutant", "period", "date"),
    "exceed_duration": _h(_card_exceed_duration, "stack", "pollutant", "period", "date"),
    "excluded": _h(_card_excluded, "any", "pollutant", "period", "date", "status", "group_by", "date_from", "date_to", "time_from", "time_to"),
    "compare": _h(_card_compare, "stack", "pollutant", "compare_by", "name_b", "target_b", "period_a", "date_a", "period_b", "date_b", "period", "date", "measure"),
    "overnight": _h(_card_overnight, "any", "pollutant", "since"),
    "region_compare": _h(_card_region_compare, "site", "pollutant", "period", "date"),
    "device_suspect": _h(_card_device_suspect, "stack", "pollutant", "period", "date"),
    "report": _h(_card_report, "any", "kind", "date", "date_from", "date_to", "time_from", "time_to", "pollutants"),
    "month_card": _h(_card_month_card, "any", "pollutant", "period"),
    "complaint": _h(_card_complaint, "site", "pollutant", "period", "date"),
    "why_now": _h(_card_why_now, "stack", "pollutant"),  # 측정값 판단 근거(12-08: 데이터 Agent 도구, 정해진 말투 고정 계획은 지움)
    "screen": _h(_card_screen, "any", "show"),
    "now_status": _h(_card_now_status, "site", "pollutant"),  # 반복형 에이전트의 data_status(12-10)
    "place_counts": _h(_card_place_counts, "any"),  # 반복형 에이전트의 data_info(지역의 사업장·굴뚝 수)
    # 반복형 에이전트의 사실 조회(12-10, app/tools/queries_facts.py)
    "events": _h(_card_events, "any", "items", "pollutant", *WHEN_KEYS, "grade", "or_above", "at_least", "below", "by", "order", "top_n", "day_before"),
    "missing": _h(_card_missing, "any", "items", "pollutant", *WHEN_KEYS, "empty_reason", "by", "order", "top_n", "day_before"),
    "stages": _h(_card_stages, "any", "items", "pollutant", *WHEN_KEYS, "grade", "or_above", "below", "by", "period_b", "sort", "top_n"),
    "needs_check": _h(_card_needs_check, "any", "items", "pollutant"),
    "place_list": _h(_card_place_list, "any", "min_stacks"),
    "compose": _h(_card_compose, "any", "items", "pollutant", "period", "date", "date_from", "date_to", "time_from", "time_to", "metric", "agg", "by",
                  "grade", "or_above", "at_least", "empty_reason", "sort", "top_n", "limit_scale", "period_b", "peaks", "per_stack", "with_stages", "wide", "below", "at_time", "last_hours"),  # 조립 조회(12-09)  # 화면과 같은 묶음(12-08 C-2, 데이터 Agent 도구)
}

TOOLS: dict[str, Handler] = {**HANDLERS, **CARD_ONLY}
AGENT_ONLY = frozenset({"hour_pattern", "empty_cells", "limit_status", "surge", "why_now", "screen", "compose", "now_status", "place_counts", "events", "missing", "stages", "needs_check", "place_list"})  # 카드가 아직 없는 도구(자유 입력으로만, 2026-12-05·06). 카드를 만들면 여기서 뺀다


FILTERABLE = frozenset({"attention", "rank", "reception", "site_view", "signal", "exceed_history"})
FILTER_KEYS = ("ratio_min", "ratio_max", "rate_min", "rate_max", "region", "region_not", "no_data")


def _row_ratio(row: dict, args: dict) -> float | None:
    """행의 기준 대비 %. 순위는 측정값 순이면 허용기준으로 환산한다."""
    for k in ("max_ratio_pct", "ratio_pct", "max_ratio"):
        if row.get(k) is not None:
            return float(row[k])
    if row.get("score") is not None:
        if args.get("metric") == "ratio":
            return float(row["score"])
        if row.get("limit_value"):
            return float(row["score"]) / float(row["limit_value"]) * 100
    return None


def narrow_scope(scope: Scope, flt: dict) -> tuple[Scope, dict]:
    """거르기의 지역 칸(region·region_not)을 조회 조건으로 옮긴다(12-06 리뷰).
    결과를 40줄로 자른 뒤에 거르면 '그중 경기도만'이 일부만 남고 문장의 개수와 표가 어긋났다.
    범위가 굴뚝 하나면 지역 조건이 뜻이 없어 그대로 둔다. 나머지 칸(기준 대비·수신률·자료 없음)은 결과에서 거른다."""
    reg, nreg = (str(flt.get(k) or "").strip() for k in ("region", "region_not"))
    if scope.kind == "stack" or not (reg or nreg):
        return scope, flt
    if scope.kind == "national" and reg and not nreg:
        label = reg
    else:
        label = scope.label + (f" 중 {reg}" if reg else "") + (f"({nreg} 제외)" if nreg else "")
    narrowed = replace(scope, label=label, also_region=[*scope.also_region, *([reg] if reg else [])],
                       not_region=[*scope.not_region, *([nreg] if nreg else [])])
    return narrowed, {k: v for k, v in flt.items() if k not in ("region", "region_not")}


def apply_filter(res: ToolResult, flt: dict, args: dict) -> ToolResult:
    """목록 결과 거르기(2026-12-05): 모델은 무엇으로 거를지만 정하고 거르기는 코드가 같은 조회 결과에서 한다(숫자는 코드).
    ratio_min·ratio_max 기준 대비 %, rate_min·rate_max 수신률 %, region 지역 이름 일부, no_data exclude(자료 없음 빼기)·only(자료 없음만)."""
    if res.status != "ok" or not res.rows:
        return res
    flt = {k: v for k, v in flt.items() if k in FILTER_KEYS and v not in (None, "")}
    if not flt:
        return res
    words = []

    def keep(row: dict) -> bool:
        r = _row_ratio(row, args)
        if "ratio_min" in flt and (r is None or r < float(flt["ratio_min"])):
            return False
        if "ratio_max" in flt and (r is None or r > float(flt["ratio_max"])):
            return False
        rate = row.get("rate_pct")
        if "rate_min" in flt and (rate is None or float(rate) < float(flt["rate_min"])):
            return False
        if "rate_max" in flt and (rate is None or float(rate) > float(flt["rate_max"])):
            return False
        where = " ".join(str(row.get(k) or "") for k in ("region", "sido", "group", "subject")).replace(" ", "")
        if "region" in flt and str(flt["region"]).replace(" ", "") not in where:
            return False
        if "region_not" in flt and str(flt["region_not"]).replace(" ", "") in where:  # '경기도 빼고'(12-05)
            return False
        nd = flt.get("no_data")
        if "no_data" in row and "n_stacks" in row:  # 묶음 행: 자료 없음 굴뚝이 하나라도 있는 묶음
            no_data = bool(row["no_data"])
        else:
            no_data = r is None if "rate_pct" not in row else not row.get("n_ok")
        if (nd == "exclude" and no_data) or (nd == "only" and not no_data):
            return False
        return True

    for k, w in (("ratio_min", "기준 대비 {}% 이상"), ("ratio_max", "기준 대비 {}% 이하"), ("rate_min", "수신률 {}% 이상"), ("rate_max", "수신률 {}% 이하"), ("region", "'{}' 지역"), ("region_not", "'{}' 제외")):
        if k in flt:
            words.append(w.format(flt[k]))
    if flt.get("no_data"):
        words.append("자료 없음 빼고" if flt["no_data"] == "exclude" else "자료 없음만")
    before = len(res.rows)
    res.rows = [r for r in res.rows if keep(r)]
    res.summary = {**(res.summary or {}), "filter": flt, "n_before_filter": before, "n_after_filter": len(res.rows)}
    res.notices.append(f"표는 조건({', '.join(words)})에 맞는 {len(res.rows)}곳만 남겼습니다(거르기 전 {before}곳). 위 문장의 개수는 거르기 전 기준입니다.")
    if before >= q.MAX_ROWS or (res.summary or {}).get("limited"):  # 수치 거르기는 아직 결과에서 한다: 잘린 표였으면 숨기지 않고 알린다
        res.notices.append(f"거르기 전 표가 {q.MAX_ROWS}곳까지만 담고 있어 조건에 맞는 곳이 더 있을 수 있습니다. 지역·기간을 좁혀 다시 물어 주십시오.")
    if not res.rows:
        res.notices.append("조건에 맞는 곳이 없습니다.")
    return res


SLOW_QUERY = "조회가 오래 걸려 멈췄습니다. 범위를 좁혀(굴뚝 하나·지역·짧은 기간) 다시 물어 주십시오."


def run_tool(tool: str, args: dict[str, Any], ctx: Ctx) -> ToolResult:
    """도구 하나를 실행한다. 모르는 도구·칸은 PlanError, 범위·기간 문제는 사용자에게 보일 결과로 돌려준다."""
    if not isinstance(args, dict):
        raise PlanError("계획의 칸 형식이 올바르지 않습니다.")
    h = TOOLS.get(tool)
    if h is None:
        raise PlanError(f"모르는 도구입니다: {tool or '-'}")
    flt = args.get("filter") if tool in FILTERABLE else None
    if flt not in (None, {}):  # 실행부에서도 형식을 본다: 잘못된 거르기를 조용히 무시하지 않고 오류로(12-08 검토. 모델 경로는 앞단 검사가 먼저 막는다)
        from app.tools.llm_schema import filter_problems

        bad = filter_problems(flt)
        if bad:
            return ToolResult(tool, "error", notices=["거르기 조건이 올바르지 않아 조회하지 않았습니다: " + "; ".join(bad[:3])])
    args = {k: v for k, v in args.items() if k != "filter"} if tool in FILTERABLE else args
    unknown = set(args) - h.args
    if unknown:
        raise PlanError(f"이 도구가 받지 않는 칸입니다: {', '.join(sorted(unknown))}")
    try:
        scope = None
        if h.want:
            scope = resolve_scope(ctx, args, tool, want=h.want)
            if isinstance(scope, ToolResult):
                return scope
        if isinstance(flt, dict) and isinstance(scope, Scope):
            scope, flt = narrow_scope(scope, flt)
        res = h.fn(ctx, args, scope)
        return apply_filter(res, flt, args) if isinstance(flt, dict) else res
    except (PeriodError, PlanError) as e:
        return ToolResult(tool, "error", notices=[str(e)])
    except ValueError as e:  # 도구가 사용자에게 보일 말로 거절한 것(예: '사업장 하나를 정해야 합니다'). 500 대신 안내로
        msg = str(e)
        return ToolResult(tool, "error", notices=[msg if re.search(r"[가-힣]", msg) else "이 조건으로는 조회할 수 없습니다. 범위·기간을 바꿔 주십시오."])
    except Exception as e:
        if type(e).__name__ == "QueryCanceled":  # DB 조회 시간 상한(app/db.py statement_timeout)
            return ToolResult(tool, "error", notices=[SLOW_QUERY])
        raise


def run_plan(plan: dict[str, Any], ctx: Ctx) -> ToolResult:
    """예전 이름(plan.card = 도구 이름). 새 코드는 run_tool을 쓴다."""
    return run_tool(str(plan.get("card") or ""), plan.get("args") or {}, ctx)


__all__ = ["AGENT_ONLY", "CARD_ONLY", "HANDLERS", "TOOLS", "Ctx", "Meta", "PlanError", "resolve_scope", "run_plan", "run_tool", "split_name_code"]
