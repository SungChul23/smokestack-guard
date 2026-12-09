"""대시보드 화면용 읽기 라우트 + 즐겨찾기 (D, spec 318).

화면이 기대하는 모양(services/dashboard-web/src/data/model.ts)을 RDS(ref·obs)에서 만든다.
- GET /api/sites            사업장 목록(굴뚝 포함). 자주 안 바뀌어 10분 캐시.
- GET /api/day              최신 시각 기준 30분 48칸(24시간)의 굴뚝별 NOx·SOx 원문.
                           적재가 30분마다라 최신 시각이 같으면 캐시를 쓴다.
- GET /api/series?stack=[&items=tsp,hcl]
                           굴뚝 한 곳의 쌓인 전체 시계열(/api/day와 같은 형식).
                           굴뚝을 눌렀을 때만 부른다. items(기본 nox,sox)로 물질을 고르고,
                           그 굴뚝이 재는 물질 목록(measured_items)을 함께 준다(spec 023).
- GET /api/decisions        굴뚝별 물질별 최신 AI 판정(spec 324, 019 ml.decision 복사본).
                           단계는 규칙 파일이, 진입 확률은 모델이 낸다.
                           최신 판정 시각이 같으면 캐시를 쓴다.
- GET/PUT/DELETE /api/favorites[/{target}]  Cognito sub 기준 즐겨찾기(app.user_favorite).
측정값이 없는 칸은 0이 아니라 상태 문구(미수신 등)나 null로 준다(012 data-model).
모든 라우트는 로그인한 회원만(CurrentUser).
"""

import logging
import time
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import CurrentUser
from app.db import get_conn
from app.logging_mw import log_activity

log = logging.getLogger("tms.api.dashboard")
router = APIRouter(prefix="/api")

SLOTS = 48
STEP = timedelta(minutes=30)
# 화면에 주는 물질. 응답은 물질마다 `<물질>`(칸 목록)·`<물질>Limit`(가장 최근 기준값)이다.
# ITEMS: 주 물질. 전국 하루(/api/day)·판정(/api/decisions)·굴뚝 시계열 기본값.
# ALL_ITEMS: 관측 표에 있는 물질 전체(Silver와 같은 순서, spec 023). 굴뚝 시계열에서만 고를 수 있다.
# 화면은 모르는 칸을 무시하므로 서버가 먼저 늘려도 깨지지 않는다.
ITEMS: tuple[str, ...] = ("nox", "sox")
ALL_ITEMS: tuple[str, ...] = ("nox", "sox", "tsp", "hcl", "co", "nh3", "hf")
MEASURED_DAYS = 30  # 굴뚝이 "재는 물질": 이 기간 안에 기준값이 있었던 물질
KST = timezone(timedelta(hours=9))

# 화면 지역 이름(짧은 이름). 목록에 전체 이름이 오면 줄여 준다.
SHORT = {
    "서울특별시": "서울",
    "인천광역시": "인천",
    "경기도": "경기",
    "강원도": "강원",
    "강원특별자치도": "강원",
    "충청북도": "충북",
    "충청남도": "충남",
    "대전광역시": "대전",
    "세종특별자치시": "세종",
    "전라북도": "전북",
    "전북특별자치도": "전북",
    "전라남도": "전남",
    "광주광역시": "광주",
    "경상북도": "경북",
    "경상남도": "경남",
    "대구광역시": "대구",
    "부산광역시": "부산",
    "울산광역시": "울산",
    "제주특별자치도": "제주",
}

Conn = Annotated[object, Depends(get_conn)]


def _rows(conn, sql: str, params: Sequence = ()) -> list:
    return conn.execute(sql, params).fetchall()


# ── 순수 함수(시험하기 쉽게 DB와 분리) ───────────────────────────────


def sigungu_of(address: str | None, given: str | None) -> str:
    if given:
        return given
    tokens = (address or "").split()
    t = tokens[1] if len(tokens) > 1 else ""
    return t if t and t[-1] in "시군구" else "기타"


def stack_keys(stack_rows: Sequence[tuple]) -> dict[str, tuple[str, str]]:
    """(stack_key, site_id, stack_code) → {stack_key: (화면 키, 굴뚝번호)}.
    같은 사업장·번호가 겹치면 -2, -3…"""
    out: dict[str, tuple[str, str]] = {}
    used: set[str] = set()
    for stack_key, site_id, code in sorted(stack_rows, key=lambda r: (r[1], str(r[2]), r[0])):
        key = f"{site_id}:{code}"
        n = 2
        while key in used:
            key = f"{site_id}:{code}-{n}"
            n += 1
        used.add(key)
        out[stack_key] = (key, key.split(":", 1)[1])
    return out


def build_sites(site_rows: Sequence[tuple], keys: dict[str, tuple[str, str]]) -> list[dict]:
    """site_rows: (site_id, 이름, 시도, 시군구, 주소, lat, lon, stack_key)."""
    sites: dict[str, dict] = {}
    for site_id, name, sido, sigungu, address, lat, lon, stack_key in site_rows:
        if lat is None or lon is None or stack_key not in keys:
            continue
        s = sites.setdefault(
            site_id,
            {
                "id": site_id,
                "name": name,
                "sido": SHORT.get(sido or "", sido or "기타"),
                "sigungu": sigungu_of(address, sigungu),
                "address": address or "",
                "lon": lon,
                "lat": lat,
                "stacks": [],
            },
        )
        key, code = keys[stack_key]
        s["stacks"].append({"key": key, "code": code})
    return [s for s in sites.values() if s["stacks"]]


def _raw(value, source_text, display_ko, status_code) -> str | None:
    """화면이 받는 원문: 정상 칸은 숫자 문자열, 상태 칸은 상태 문구. 값이 없는 정상 칸은 null."""
    if status_code == 0:
        return None if value is None else repr(float(value)).removesuffix(".0")
    return source_text or display_ko


def epoch_ms(naive_kst: datetime) -> int:
    return int(naive_kst.replace(tzinfo=KST).timestamp() * 1000)


def build_day(
    latest: datetime,
    rows: Sequence[tuple],
    keys: dict[str, tuple[str, str]],
    count: int = SLOTS,
    items: Sequence[str] = ITEMS,
) -> dict:
    """rows: (stack_key, item, 시각, 값, 기준값, 원문 상태, 표시 문구, 상태 번호).
    latest에서 거슬러 count칸(30분)을 만든다. 기본은 하루(48칸). items 밖의 물질은 버린다."""
    slots = [latest - STEP * (count - 1 - i) for i in range(count)]
    index = {t: i for i, t in enumerate(slots)}
    stacks: dict[str, dict] = {}
    for stack_key, item, at, value, limit, source_text, display_ko, status_code in rows:
        i, k = index.get(at), keys.get(stack_key)
        if i is None or k is None or item not in items:
            continue
        e = stacks.get(k[0])
        if e is None:
            e = stacks[k[0]] = {}
            for name in items:
                e[name] = [None] * count
                e[f"{name}Limit"] = None
        e[item][i] = _raw(value, source_text, display_ko, status_code)
        if limit is not None and e.get(f"{item}LimitAt", slots[0] - STEP) <= at:
            e[f"{item}Limit"] = repr(float(limit)).removesuffix(".0")
            e[f"{item}LimitAt"] = at  # 가장 최근 기준값을 쓴다
    for e in stacks.values():
        for name in items:
            e.pop(f"{name}LimitAt", None)
    return {"times": [epoch_ms(t) for t in slots], "stacks": stacks}


def build_decisions(rows: Sequence[tuple], keys: dict[str, tuple[str, str]]) -> dict:
    """rows: (stack_key, item, 단계, 규칙, 진입 확률, 지금 비율, 기준 시각, 규칙 버전).
    화면 키(/api/day와 같다) → 물질 → {stage, rule, prob, ratio, at}.
    빈 값은 null 그대로(0으로 채우지 않음)."""
    items: dict[str, dict] = {}
    as_of: dict[str, int] = {}
    versions: set[str] = set()
    for stack_key, item, stage, rule, prob, ratio, at, version in rows:
        k = keys.get(stack_key)
        if k is None or item not in ITEMS:
            continue
        ms = epoch_ms(at)
        items.setdefault(k[0], {})[item] = {
            "stage": stage,
            "rule": rule,
            "prob": prob,
            "ratio": ratio,
            "at": ms,
        }
        as_of[item] = max(as_of.get(item, 0), ms)
        versions.add(version)
    return {"as_of": as_of, "items": items, "rules_version": ", ".join(sorted(versions)) or None}


# ── 캐시: 적재가 30분마다라 같은 시각의 응답은 모두에게 같다 ─────────────

_cache: dict[str, tuple] = {}


def _cached(name: str, token, ttl: float, make, limit: int | None = None):
    """limit: 같은 접두어("series:")의 항목이 이만큼을 넘으면 가장 오래된 것부터 버린다."""
    hit = _cache.get(name)
    now = time.monotonic()
    if hit and hit[0] == token and now - hit[1] < ttl:
        return hit[2]
    value = make()
    _cache.pop(name, None)
    _cache[name] = (token, now, value)
    if limit is not None:
        prefix = name.split(":", 1)[0] + ":"
        same = [k for k in _cache if k.startswith(prefix)]
        for k in same[: max(0, len(same) - limit)]:
            del _cache[k]
    return value


# 화면 굴뚝 목록. 사업장 목록에서 온 굴뚝 + NOx·SOx 관측이 있는 굴뚝만(spec 023).
# 7개 물질 적재 뒤 먼지·HCl만 재는 굴뚝이 ref.stack에 새로 들어오는데, 그대로 넣으면
# 같은 사업장·번호의 -2 순서가 바뀌어 기존 굴뚝의 화면 키(즐겨찾기·AI 예측 연결)가 달라진다.
# 12-08까지 관측으로 등록된 굴뚝은 모두 NOx·SOx 행으로 등록됐으므로 목록·키가 그 전과 같다.
STACK_SQL = """
SELECT v.stack_key, v.site_id, v.stack_code FROM ref.v_stack v
WHERE v.site_id IS NOT NULL
  AND (v.source = 'site_list' OR EXISTS (
    SELECT 1 FROM obs.measurement_30m m
    WHERE m.stack_key = v.stack_key AND m.item IN ('nox', 'sox')
  ))
"""
SITE_SQL = """
SELECT si.site_id, si.display_name, si.region_sido, si.region_sigungu,
       si.address, si.lat, si.lon, st.stack_key
FROM ref.site si JOIN ref.v_stack st ON st.site_id = si.site_id
WHERE si.lat IS NOT NULL AND si.lon IS NOT NULL
"""
LATEST_SQL = "SELECT max(measured_at) FROM obs.measurement_30m"
# 굴뚝 한 곳의 전체 시계열. 한 해(17,568칸)를 넘기면 최근 한 해만 준다
MAX_SERIES_SLOTS = 48 * 366
MAX_CACHED_SERIES = 40
SERIES_SQL = """
SELECT m.stack_key, m.item, m.measured_at, m.value, m.limit_value,
       c.source_text, c.display_ko, m.status_code
FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
WHERE m.stack_key = %s AND m.measured_at >= %s AND m.measured_at <= %s
  AND m.item = ANY(%s)
"""
# 굴뚝이 재는 물질. 물질마다 기본 키(stack_key, item, measured_at)로 한 행만 찾는다
MEASURED_ITEMS_SQL = """
SELECT it.item FROM unnest(%s::text[]) AS it(item)
WHERE EXISTS (
  SELECT 1 FROM obs.measurement_30m m
  WHERE m.stack_key = %s AND m.item = it.item
    AND m.measured_at >= %s AND m.limit_value IS NOT NULL
)
"""
DAY_SQL = """
SELECT m.stack_key, m.item, m.measured_at, m.value, m.limit_value,
       c.source_text, c.display_ko, m.status_code
FROM obs.measurement_30m m JOIN ref.status_code c ON c.code = m.status_code
WHERE m.measured_at > %s AND m.measured_at <= %s
  AND m.item = ANY(%s)
"""


# 물질마다 최신 판정 시각. GROUP BY로 표 전체를 훑지 않고 물질별 max를 따로 구한다
# (PK가 measured_at부터라 뒤에서부터 찾는다). ml.decision은 30분마다 약 6천 행씩 늘어난다
# (2026-12-04 운영: 에이전트의 사업장 범위 판정 조회가 116초 걸린 뒤 함께 고침).
DECISION_LATEST_SQL = """
SELECT it.item, (SELECT max(d.measured_at) FROM ml.decision d WHERE d.item = it.item)
FROM unnest(%s::text[]) AS it(item)
"""
DECISION_SQL = """
SELECT d.stack_key, d.item, d.stage, d.rule, d.entry_prob_60m, d.ratio_pct,
       d.measured_at, d.rules_version
FROM unnest(%s::text[], %s::timestamp[]) AS l(item, at)
JOIN ml.decision d ON d.measured_at = l.at AND d.item = l.item
"""


@router.get("/sites")
def sites(user: CurrentUser, conn: Conn) -> list[dict]:
    def make():
        keys = stack_keys(_rows(conn, STACK_SQL))
        return build_sites(_rows(conn, SITE_SQL), keys)

    return _cached("sites", None, 600, make)


@router.get("/day")
def day(user: CurrentUser, conn: Conn) -> dict:
    latest = conn.execute(LATEST_SQL).fetchone()[0]
    if latest is None:
        raise HTTPException(
            status_code=404, detail={"code": "no_data", "message": "관측이 아직 없다"}
        )

    def make():
        keys = stack_keys(_rows(conn, STACK_SQL))
        rows = _rows(conn, DAY_SQL, (latest - STEP * SLOTS, latest, list(ITEMS)))
        return build_day(latest, rows, keys)

    return _cached("day", latest, 3600, make)


def parse_items(raw: str | None) -> tuple[str, ...]:
    """?items= 값(쉼표 구분) → ALL_ITEMS 순서의 물질 튜플. 없으면 주 물질(ITEMS)."""
    if raw is None:
        return ITEMS
    asked = {x.strip() for x in raw.split(",") if x.strip()}
    unknown = sorted(asked - set(ALL_ITEMS))
    if not asked or unknown:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "bad_item",
                "message": f"모르는 물질: {', '.join(unknown) or '(비어 있음)'}",
            },
        )
    return tuple(i for i in ALL_ITEMS if i in asked)


@router.get("/series")
def series(stack: str, user: CurrentUser, conn: Conn, items: str | None = None) -> dict:
    """굴뚝 한 곳의 지금까지 쌓인 전체 시계열(30분 칸). 형식은 /api/day와 같다.
    굴뚝을 눌렀을 때만 부르고, 달력·기간 버튼이 닿는 범위가 된다.
    items(쉼표 구분, 기본 nox,sox)로 물질을 고르고, 그 굴뚝이 재는 물질(measured_items)을 함께 준다.
    최신 시각이 같으면 굴뚝·물질 목록별로 캐시한다."""
    chosen = parse_items(items)
    latest = conn.execute(LATEST_SQL).fetchone()[0]
    if latest is None:
        raise HTTPException(
            status_code=404, detail={"code": "no_data", "message": "관측이 아직 없다"}
        )

    def make():
        keys = stack_keys(_rows(conn, STACK_SQL))
        db_key = next((k for k, v in keys.items() if v[0] == stack), None)
        if db_key is None:
            raise HTTPException(
                status_code=404, detail={"code": "no_stack", "message": "없는 굴뚝이다"}
            )
        rows = _rows(
            conn, SERIES_SQL, (db_key, latest - STEP * (MAX_SERIES_SLOTS - 1), latest, list(chosen))
        )
        if not rows:
            raise HTTPException(
                status_code=404, detail={"code": "no_data", "message": "이 굴뚝의 관측이 없다"}
            )
        first = min(r[2] for r in rows)
        count = int((latest - first) / STEP) + 1
        measured = {
            r[0]
            for r in _rows(
                conn,
                MEASURED_ITEMS_SQL,
                (list(ALL_ITEMS), db_key, latest - timedelta(days=MEASURED_DAYS)),
            )
        }
        out = build_day(latest, rows, keys, count, chosen)
        out["measured_items"] = [i for i in ALL_ITEMS if i in measured]
        return out

    return _cached(
        f"series:{stack}:{','.join(chosen)}", latest, 3600, make, limit=MAX_CACHED_SERIES
    )


@router.get("/decisions")
def decisions(user: CurrentUser, conn: Conn) -> dict:
    """굴뚝별 물질별 최신 AI 판정(spec 324). 물질마다 가장 최근 판정 시각의 행만 준다.
    판정이 아직 없으면 404가 아니라 빈 목록(화면은 배지만 그리지 않는다)."""
    latest = tuple(
        sorted(
            (str(i), t)
            for i, t in _rows(conn, DECISION_LATEST_SQL, [list(ITEMS)])
            if t is not None
        )
    )
    if not latest:
        return {"as_of": {}, "items": {}, "rules_version": None}

    def make():
        keys = stack_keys(_rows(conn, STACK_SQL))
        params = [[i for i, _ in latest], [t for _, t in latest]]
        return build_decisions(_rows(conn, DECISION_SQL, params), keys)

    return _cached("decisions", latest, 3600, make)


# ── 즐겨찾기 (app.user_favorite: user_sub, target) ──────────────────────

MAX_TARGET = 200


class Favorites(BaseModel):
    targets: list[str]


def _target(value: str) -> str:
    t = value.strip()
    if not t or len(t) > MAX_TARGET:
        raise HTTPException(
            status_code=400, detail={"code": "invalid_target", "message": "대상 이름이 맞지 않는다"}
        )
    return t


@router.get("/favorites")
def favorites(user: CurrentUser, conn: Conn) -> Favorites:
    rows = _rows(
        conn,
        "SELECT target FROM app.user_favorite WHERE user_sub = %s ORDER BY created_at, target",
        (user["sub"],),
    )
    return Favorites(targets=[r[0] for r in rows])


@router.put("/favorites/{target:path}")
def add_favorite(target: str, user: CurrentUser, conn: Conn) -> Favorites:
    conn.execute(
        "INSERT INTO app.user_favorite (user_sub, target) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (user["sub"], _target(target)),
    )
    conn.commit()
    log_activity("favorite_add", user["sub"], target=_target(target))  # 사용 현황 (A, 014)
    return favorites(user, conn)


@router.delete("/favorites/{target:path}")
def remove_favorite(target: str, user: CurrentUser, conn: Conn) -> Favorites:
    conn.execute(
        "DELETE FROM app.user_favorite WHERE user_sub = %s AND target = %s",
        (user["sub"], _target(target)),
    )
    conn.commit()
    log_activity("favorite_remove", user["sub"], target=_target(target))  # 사용 현황 (A, 014)
    return favorites(user, conn)
