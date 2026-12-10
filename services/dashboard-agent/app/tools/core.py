"""도구 공통: 기간, DB 어댑터, 결과 모양, 대상(범위) 해석.

시각은 모두 KST 벽시계(timezone 없는 datetime)다. 측정 칸은 30분이고 칸의 시각(measured_at)이 하루를 가른다
(의미 뷰의 obs_date = measured_at::date). 그래서 기간은 [시작, 끝) 반열린 구간이다: 어제 = 00:00 칸부터 23:30 칸까지 48칸.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Protocol

SLOT = timedelta(minutes=30)
ITEMS = ("nox", "sox")  # 조회 도구·AI 판정이 보는 물질(AI 예측은 이 2종뿐). 다른 도구를 7종으로 넓힐 때 ALL_ITEMS로 옮긴다
# 관측 DB에 있는 물질 7종(12-09 확인: obs.measurement_30m CHECK, A 적재·백필). 리포트는 7종을 계산하고 표시는 2종을 고른다
ALL_ITEMS = ("nox", "sox", "tsp", "hcl", "co", "nh3", "hf")
# 먼지는 TSP로 부른다(12-10 사용자). 사용자가 쓴 '먼지'는 그대로 알아듣고, 법령 쪽은 법령의 말(먼지)을 쓴다
ITEM_LABEL = {"nox": "NOx", "sox": "SOx", "tsp": "TSP", "hcl": "HCl", "co": "CO", "nh3": "NH3", "hf": "HF"}
ITEM_UNIT = {"tsp": "mg/Sm³"}  # 먼지만 다르다(허용기준 3.5~52, 12-09 조회). 나머지는 ppm


def unit_of(item: str) -> str:
    return ITEM_UNIT.get(item, "ppm")


def unit_of_label(label: str | None) -> str:
    """결과의 물질 이름('TSP') → 단위. 문장을 만드는 쪽(render)은 코드가 아니라 이름을 갖고 있다."""
    return next((unit_of(k) for k, v in ITEM_LABEL.items() if v == label), "ppm")


# ── DB ────────────────────────────────────────────────────────
class Db(Protocol):
    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict]: ...


class PsycopgDb:
    """psycopg 연결을 감싼다. 읽기만 한다."""

    def __init__(self, conn) -> None:  # noqa: ANN001
        self.conn = conn

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict]:
        from psycopg.rows import dict_row

        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())


# ── 기간 ──────────────────────────────────────────────────────
PERIOD_IDS = ("latest", "yesterday", "today", "h24", "h72", "month", "last_month", "date")
# 카드 경로에서만 쓰는 기간. 모델이 고르는 도구 스키마(llm_schema)는 PERIOD_IDS에서 만들어지므로 여기에 넣지 않는다(넣으면 캐시된 프롬프트와 도구 선택이 바뀐다).
CARD_ONLY_PERIODS = ("week", "this_week", "last_week")
# 모델 도구에도 따로 넣는 주 단위 기간(llm_schema·prompts가 PERIOD_IDS 뒤에 붙인다). 이번 주·지난주는 달력 주(월~일): 모델이 날짜를 세지 않게 코드가 정한다(12-07 결정,
# 운영: '이번주 경기도 초과'를 지난 7일로 답함)
WEEK_PERIODS = ("week", "this_week", "last_week")
# '지금'(latest)은 가장 최근 한 칸(30분)만(12-07 2차 결정: 3시간 창이면 굴뚝마다 다른 시각의 값이 섞였다. 그 칸에 값이 없는 굴뚝은 '자료 없음').
# 자료가 실제 시각보다 늦으면(LAG_NOTICE_HOURS 이상) 답에 지연을 알린다(chat.lag_note). 공개 API 지연은 평소 약 70분
# 등급(12-07 결정, rules.json v1 문턱): 값 하나는 넘은 가장 높은 등급 하나다(85% = 경고, 주의이면서 경고가 아니다).
# '주의' = 등급이 주의(70~80), '주의 이상' = 등급이 주의·경고·위험·초과(70~). 문턱을 바꾸면 여기만 고친다
GRADES = (("초과", 100.0), ("위험", 90.0), ("경고", 80.0), ("주의", 70.0))
# 초과는 허용기준의 100% 이상이다(12-10 결정: E 판정 규칙·A 집계·화면과 같게. 정확히 100%도 초과). 초과를 가르는 곳은 모두 아래를 쓴다
EXCEED_PCT = 100.0
EXCEED_SQL = ">= 100"
NOT_EXCEED_SQL = "< 100"
GRADE_RANK = {"정상": 0, "주의": 1, "경고": 2, "위험": 3, "초과": 4}


def is_exceed(ratio: float | None) -> bool:
    return ratio is not None and float(ratio) >= EXCEED_PCT


def grade_of(ratio: float | None) -> str | None:
    """기준 대비 % → 등급 하나(정상·주의·경고·위험·초과). 값이 없으면 None."""
    if ratio is None:
        return None
    if is_exceed(ratio):
        return "초과"
    return next((name for name, low in GRADES[1:] if float(ratio) >= low), "정상")


def grade_sql(expr: str, grade: str, or_above: bool) -> str:
    """등급 → SQL 조건(문턱은 이 파일의 상수라 글로 넣는다). grade_of와 같은 경계."""
    if grade == "초과":
        return f"{expr} {EXCEED_SQL}"
    lows = dict(GRADES)
    low = lows[grade]
    if or_above:
        return f"{expr} >= {low:g}"
    nxt = min(v for v in lows.values() if v > low)
    return f"{expr} >= {low:g} AND {expr} " + (NOT_EXCEED_SQL if nxt == EXCEED_PCT else f"< {nxt:g}")


def grade_range(grade: str, or_above: bool) -> str:
    """등급의 기준 대비 구간 글('70~80%', '70% 이상')."""
    lows = dict(GRADES)
    low = lows[grade]
    if or_above or grade == "초과":
        return f"{int(low)}% 이상"
    nxt = min(v for v in lows.values() if v > low)
    return f"{int(low)}~{int(nxt)}%"


LATEST_HOURS = 0.5
LATEST_LABEL = "가장 최근 측정분(30분 한 칸)"
LAG_NOTICE_HOURS = 2


@dataclass(frozen=True)
class Period:
    id: str
    label: str
    start: datetime  # 포함
    end: datetime  # 제외(자료가 아직 없는 미래는 최신 칸 다음으로 잘린다)
    slots: int  # [start, end)에 있어야 할 30분 칸 수


class PeriodError(ValueError):
    pass


def _slots(start: datetime, end: datetime) -> int:
    return max(int((end - start) / SLOT), 0)


WEEK_KO = "월화수목금토일"


def _day(d: date) -> str:
    return f"{d.isoformat()}({WEEK_KO[d.weekday()]})"


def date_table(now: datetime) -> str:
    """상대 날짜를 모델이 계산하지 않고 고르게 하는 날짜표(2026-12-03). 실제 Haiku가 '지난주 화요일'을 이틀 틀렸다(11-19, 정답 11-17).
    오늘·어제·그저께, 이번 주(월~오늘), 지난주·지지난주(월~일)를 날짜(요일)로 적는다. 같은 뜻의 다른 말(그제·저번주·저저번주)은 모델이 짝짓는다. 이보다 먼 날은 모델이 이 표에서 세거나 묻는다."""
    today = now.date()
    d = _day
    mon = today - timedelta(days=today.weekday())
    this_week = " ".join(d(mon + timedelta(days=i)) for i in range(today.weekday() + 1))
    last_week = " ".join(d(mon - timedelta(days=7 - i)) for i in range(7))
    week_before = " ".join(d(mon - timedelta(days=14 - i)) for i in range(7))
    return (f"[날짜표] 오늘 {d(today)} · 어제 {d(today - timedelta(days=1))} · 그저께 {d(today - timedelta(days=2))}\n"
            f"  이번 주(월~오늘): {this_week}\n  지난주(월~일): {last_week}\n"
            f"  지지난주(월~일): {week_before}")


def resolve_period(period_id: str, now: datetime, as_of: datetime | None, day: date | str | None = None) -> Period:
    """기간 id → 구간. 끝은 최신 자료 시각(as_of)을 넘지 않는다: 아직 오지 않은 칸을 빠진 칸으로 세지 않기 위해서다."""
    if period_id not in PERIOD_IDS and period_id not in CARD_ONLY_PERIODS:
        raise PeriodError(f"지원하지 않는 기간입니다: {period_id}")
    today0 = datetime.combine(now.date(), datetime.min.time())
    cap = as_of + SLOT if as_of else now  # 최신 칸까지 포함(그 뒤는 아직 오지 않은 칸)
    if period_id == "latest":
        start, end, label = cap - SLOT, cap, LATEST_LABEL
    elif period_id == "yesterday":
        start, end = today0 - timedelta(days=1), today0
        label = f"{_day(start.date())} 하루"
    elif period_id == "today":
        start, end, label = today0, cap, f"{_day(today0.date())} 현재까지"
    elif period_id == "week":  # 지난 7일: 완결된 날 기준(어제까지 7일)
        start, end = today0 - timedelta(days=7), today0
        label = f"{start.date()} ~ {(today0 - timedelta(days=1)).date()} 지난 7일"
    elif period_id == "this_week":  # 이번 주: 월요일 0시 ~ 지금
        start, end = today0 - timedelta(days=today0.weekday()), cap
        label = f"이번 주({_day(start.date())} ~ 현재)"
    elif period_id == "last_week":  # 지난주: 지난 월요일 0시 ~ 이번 월요일 0시
        end = today0 - timedelta(days=today0.weekday())
        start = end - timedelta(days=7)
        label = f"지난주({_day(start.date())} ~ {_day((end - timedelta(days=1)).date())})"
    elif period_id == "h24":
        start, end, label = cap - timedelta(hours=24), cap, "최근 24시간"
    elif period_id == "h72":
        start, end, label = cap - timedelta(hours=72), cap, "최근 3일"
    elif period_id == "month":
        start, end, label = today0.replace(day=1), cap, f"{today0.year}-{today0.month:02d} 이번 달 현재까지"
    elif period_id == "last_month":
        end = today0.replace(day=1)
        start = (end - timedelta(days=1)).replace(day=1)
        label = f"{start.year}-{start.month:02d} 지난달"
    else:  # date
        if day is None:
            raise PeriodError("날짜를 정해 주십시오.")
        try:
            d = day if isinstance(day, date) else date.fromisoformat(str(day))
        except ValueError as e:
            raise PeriodError(f"날짜는 YYYY-MM-DD로 적어 주십시오: {day}") from e
        if d > now.date():  # 모델이 상대 날짜('지난주 화요일')를 계산해 넣을 때 앞날로 넘어가는 실수를 막는다
            raise PeriodError(f"아직 오지 않은 날짜는 조회할 수 없습니다: {d}")
        start = datetime.combine(d, datetime.min.time())
        end, label = start + timedelta(days=1), f"{_day(d)} 하루"  # 요일을 붙여 모델이 날짜를 잘못 골랐을 때 사용자가 알아채게 한다
    if as_of is not None:
        end = min(end, cap)  # 자료가 아직 없는 칸은 빠진 칸이 아니다
    return Period(period_id, label, start, end, _slots(start, end))


# ── 결과 ──────────────────────────────────────────────────────
@dataclass
class Meta:
    item: str | None = None
    period_label: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    as_of: datetime | None = None
    basis: str = "정상 관측만으로 계산했고 상태 행(미수신·점검 등)은 뺐습니다."
    standard_note: str = "허용기준은 자료에 실린 굴뚝별 값이며, 법적 위반 여부를 판정하지 않습니다."
    semantic_version: str = "v1"


@dataclass
class ToolResult:
    tool: str
    status: str  # ok | empty | needs_input | error
    title: str = ""
    columns: list[dict] = field(default_factory=list)  # {key, label, unit?}
    rows: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)  # 표 위의 핵심 값(값 하나짜리 결과도 여기)
    meta: Meta = field(default_factory=Meta)
    notices: list[str] = field(default_factory=list)
    needs: dict | None = None  # {slot, message, options:[{id,label}]} — 카드를 만들 재료(문구는 코드가 정한다)

    def to_dict(self) -> dict:
        def conv(v: Any) -> Any:
            if isinstance(v, datetime):
                return v.isoformat(timespec="minutes")
            if isinstance(v, dict):
                return {k: conv(x) for k, x in v.items()}
            if isinstance(v, list):
                return [conv(x) for x in v]
            return v

        return conv(asdict(self))


def col(key: str, label: str, unit: str | None = None) -> dict:
    return {"key": key, "label": label, **({"unit": unit} if unit else {})}


def latest_as_of(db: Db, now: datetime | None = None) -> datetime | None:
    """가장 최근 측정 칸. now를 주면 그 시각까지의 칸만 본다(AGENT_FIXED_NOW로 과거 시점을 시험할 때 '지금'이 그 시점이 되게).
    운영에서는 미래 칸이 없으므로 결과가 같다."""
    if now is None:
        rows = db.query("SELECT max(measured_at) AS t FROM obs.measurement_30m")
    else:
        rows = db.query("SELECT max(measured_at) AS t FROM obs.measurement_30m WHERE measured_at <= %s", [now])
    return rows[0]["t"] if rows else None


# ── 대상(범위) ────────────────────────────────────────────────
@dataclass
class Scope:
    kind: str  # stack | stacks | site | sites | region | national
    label: str
    stack_key: str | None = None
    site_ids: list[str] = field(default_factory=list)
    region: str | None = None
    # 목록 거르기의 지역 조건(12-06 리뷰): 결과를 40줄로 자른 뒤가 아니라 조회 조건으로 건다. 범위 조건과 AND.
    also_region: list[str] = field(default_factory=list)
    not_region: list[str] = field(default_factory=list)
    stack_keys: list[str] = field(default_factory=list)  # kind=stacks: 앞 단계 결과의 굴뚝들(12-09)

    def sql(self) -> tuple[str, list]:
        """v_stack(s)·site(si)에 거는 조건. 값은 모두 바인딩 인자다."""
        cond, args = self._base_sql()
        for r in self.also_region:
            rc, ra = region_cond(r)
            cond, args = f"{cond} AND {rc}", [*args, *ra]
        for r in self.not_region:
            rc, ra = region_cond(r)
            cond, args = f"{cond} AND NOT {rc}", [*args, *ra]
        return cond, args

    def _base_sql(self) -> tuple[str, list]:
        if self.kind == "stack":
            return "s.stack_key = %s", [self.stack_key]
        if self.kind == "stacks":
            return "s.stack_key = ANY(%s)", [self.stack_keys]
        if self.kind in ("site", "sites"):
            return "s.site_id = ANY(%s)", [self.site_ids]
        if self.kind == "region":
            return region_cond(self.region or "")
        return "TRUE", []


def stacks_sql(where: str) -> str:
    """범위의 굴뚝(WITH st AS (...)의 안쪽). 글자 칸을 바이트 순서로 읽는다: 언어 순서로 한글 굴뚝 키를 수십만 줄 정렬하면 운영에서 13초, 바이트 순서는 1.2초다(12-10).
    여기서 한 번 정하면 st.stack_key를 쓰는 뒤의 묶기·중복 제거·조인이 모두 따른다."""
    cols = ", ".join(f'{c} COLLATE "C" AS {c.split(".")[1]}' for c in ("s.stack_key", "s.stack_code", "si.site_id", "si.display_name", "si.region_sido", "si.region_sigungu"))
    return f"SELECT s.stack_key AS raw_key, {cols} FROM ref.v_stack s JOIN ref.site si ON si.site_id = s.site_id WHERE {where}"


def stacks_on(scope: Scope, t: str) -> str:
    """원본 측정 표(별칭 t)와 st를 잇는 식. 넓은 범위는 바이트 순서로(DB가 정렬해 이어도 빠르다), 사업장·굴뚝은 굴뚝 키 색인을 쓰도록 원래 키로."""
    return f'{t}.stack_key COLLATE "C" = st.stack_key' if scope.kind in ("national", "region") else f"{t}.stack_key = st.raw_key"


# 사람들이 부르는 시·도 이름 → 자료의 이름. 나머지(경기·서울·부산·화성…)는 앞부분이 같아 그대로 맞는다.
# '서울시'·'전북'·'전북특별자치도'를 못 찾던 것(12-10 운영). '광주시'는 경기도 광주시와 같은 말이라 넣지 않는다
REGION_ALIASES = {"충북": "충청북도", "충남": "충청남도", "전북": "전라북도", "전남": "전라남도", "경북": "경상북도", "경남": "경상남도",
                  "전북특별자치도": "전라북도", "강원특별자치도": "강원도", "제주도": "제주특별자치도",
                  **{f"{x}시": x for x in ("서울", "부산", "대구", "인천", "대전", "울산", "세종")}}


def region_key(text: str) -> str:
    t = text.strip()
    return REGION_ALIASES.get(t, t)


def region_cond(text: str) -> tuple[str, list]:
    """지역 이름 → ref.site(si) 조건. 한 낱말은 시·도나 시·군·구의 앞부분. 띄어 쓴 '시·도 시·군·구'('경기 이천', '경기도 이천시')는
    둘 다 맞는 곳(12-07 운영: '경기 이천'을 통째로 앞부분 비교해 못 찾음). 띄어 쓴 시·군·구 이름('수원시 장안구')도 그대로 맞춘다."""
    words = text.split()
    whole = f"{region_key(text)}%"
    one = "(coalesce(si.region_sido, '') LIKE %s OR coalesce(si.region_sigungu, '') LIKE %s)"
    if len(words) < 2:
        return one, [whole, whole]
    return (f"({one} OR (coalesce(si.region_sido, '') LIKE %s AND coalesce(si.region_sigungu, '') LIKE %s))",
            [whole, whole, f"{region_key(words[0])}%", f"{' '.join(words[1:])}%"])


_NORM_DROP = re.compile(r"주식회사|\(주\)|㈜|\(유\)|[\s()·.,\-]")


def norm_name(text: str) -> str:
    """사업장 이름 비교용 정규화: 법인 표기·공백·괄호를 없애고 소문자로."""
    return _NORM_DROP.sub("", text).lower()


# SQL에서도 같은 정규화를 한다(standard_conforming_strings 켜짐: 역슬래시는 그대로 정규식에 들어간다)
NORM_SQL = r"lower(regexp_replace(regexp_replace({col}, '주식회사|\(주\)|㈜|\(유\)', '', 'g'), '[\s()·.,\-]', '', 'g'))"


def _esc_like(text: str) -> str:
    return re.sub(r"([%_\\])", r"\\\1", text)


def find_sites(db: Db, text: str, limit: int = 8) -> list[dict]:
    """이름으로 사업장 후보를 찾는다. 정확히 같은 이름 → 이름으로 시작 → 이름을 포함 순서.
    영문 약칭은 두 표기로 함께 찾는다('SK에너지'·'에스케이에너지', 12-06). 통째로 못 찾으면 조각으로(_find_by_parts)."""
    from app.site_names import variants

    if not norm_name(text):
        return []
    expr = NORM_SQL.format(col="si.display_name")
    best: dict[str, dict] = {}
    for v in variants(text):
        n = norm_name(v)
        if not n:
            continue
        for r in db.query(
            f"""
            SELECT si.site_id, si.display_name, si.region_sido, si.region_sigungu,
                   (SELECT array_agg(s.stack_code ORDER BY s.stack_code) FROM ref.v_stack s WHERE s.site_id = si.site_id) AS stack_codes,
                   CASE WHEN {expr} = %s THEN 0 WHEN {expr} LIKE %s THEN 1 ELSE 2 END AS match_rank
            FROM ref.site si
            WHERE {expr} LIKE %s
            ORDER BY match_rank, length(si.display_name), si.site_id
            LIMIT %s
            """,
            [n, _esc_like(n) + "%", "%" + _esc_like(n) + "%", limit],
        ):
            if r["site_id"] not in best or r["match_rank"] < best[r["site_id"]]["match_rank"]:
                best[r["site_id"]] = r
    rows = sorted(best.values(), key=lambda r: (r["match_rank"], len(r["display_name"]), r["site_id"]))[:limit]
    if rows or re.search(r"\s\d+(?:-\d+)?\s*$", str(text)):  # 끝의 맨 숫자('가나에너지 1')는 부르는 쪽이 굴뚝 번호로 떼어 다시 찾는다
        return rows
    return _find_by_parts(db, text, limit)


def _find_by_parts(db: Db, text: str, limit: int) -> list[dict]:
    """통째로 못 찾았을 때(12-06): 이름을 회사·지점·지역 조각으로 나눠 회사를 건지고, 여럿이면 나머지 조각으로 좁힌다(app.site_names).
    오타로 회사를 못 건지면 빈 목록(심한 오타)."""
    from app.site_names import match, parse

    sites = [parse(r["site_id"], r["display_name"], r["region_sido"] or "", r["region_sigungu"] or "")
             for r in db.query("SELECT site_id, display_name, region_sido, region_sigungu FROM ref.site")]
    _how, found = match(text, sites)
    ids = [s.site_id for s in found][:limit]
    if not ids:
        return []
    rows = db.query(
        """SELECT si.site_id, si.display_name, si.region_sido, si.region_sigungu,
                  (SELECT array_agg(s.stack_code ORDER BY s.stack_code) FROM ref.v_stack s WHERE s.site_id = si.site_id) AS stack_codes, 1 AS match_rank
           FROM ref.site si WHERE si.site_id = ANY(%s)""",
        [ids],
    )
    order = {i: k for k, i in enumerate(ids)}
    return sorted(rows, key=lambda r: order.get(r["site_id"], 99))


def site_screen_codes(db: Db, site_id: str) -> list[tuple[str, str]]:
    """사업장의 굴뚝: [(화면 굴뚝 번호, stack_key)]. 같은 사업장에 같은 번호가 겹치면(운영 4곳, 2026-12-04) 둘째부터 '15-2', '15-3'.
    규칙은 대시보드 API(dashboard-api app/dashboard.py stack_keys)와 같다: (번호, stack_key) 문자 순서. 화면이 보낸 'S:15-2'를 그대로 찾는다."""
    return _screen_codes(db.query("SELECT stack_key, stack_code FROM ref.v_stack WHERE site_id = %s", [site_id]))


def _screen_codes(rows: list[dict]) -> list[tuple[str, str]]:
    """한 사업장의 굴뚝 행 → [(화면 굴뚝 번호, stack_key)]."""
    used: set[str] = set()
    out: list[tuple[str, str]] = []
    for r in sorted(rows, key=lambda r: (str(r["stack_code"]), r["stack_key"])):
        code, n = str(r["stack_code"]), 2
        while code in used:
            code = f"{r['stack_code']}-{n}"
            n += 1
        used.add(code)
        out.append((code, r["stack_key"]))
    return out


def stack_key_of(db: Db, site_id: str, stack_code: str) -> str | None:
    return next((k for c, k in site_screen_codes(db, site_id) if c == str(stack_code)), None)


def stack_refs(db: Db, keys: list[str]) -> dict[str, tuple[str, str]]:
    """stack_key 여럿 → {stack_key: (보이는 이름, 화면과 같은 대상 id '사업장id:굴뚝번호'(겹치면 '-2'))}. 사업장에 연결되지 않은 굴뚝은 없다.
    몇 곳이든 조회 두 번(12-10: 굴뚝마다 8번씩 물어 표 뒤의 후속 질문이 15초 늦었다)."""
    want = sorted({k for k in keys if k})
    if not want:
        return {}
    sites = sorted({r["site_id"] for r in db.query("SELECT site_id FROM ref.v_stack WHERE stack_key = ANY(%s) AND site_id IS NOT NULL", [want])})
    if not sites:
        return {}
    by_site: dict[str, list[dict]] = {}
    for r in db.query("SELECT s.site_id, s.stack_key, s.stack_code, si.display_name FROM ref.v_stack s LEFT JOIN ref.site si ON si.site_id = s.site_id WHERE s.site_id = ANY(%s)", [sites]):
        by_site.setdefault(r["site_id"], []).append(r)
    out: dict[str, tuple[str, str]] = {}
    for sid, rows in sorted(by_site.items()):
        name = rows[0]["display_name"]
        for code, key in _screen_codes(rows):
            if key in want:
                out.setdefault(key, (f"{name} 굴뚝 {code}" if name else key, f"{sid}:{code}"))
    return out


def target_of(db: Db, stack_key: str) -> str | None:
    """stack_key → 대상 id. 사업장에 연결되지 않은 굴뚝이면 None. 여러 곳이면 stack_refs를 한 번 부른다."""
    ref = stack_refs(db, [stack_key]).get(stack_key)
    return ref[1] if ref else None


def stack_label(db: Db, stack_key: str) -> str:
    ref = stack_refs(db, [stack_key]).get(stack_key)
    return ref[0] if ref else stack_key
