"""AI 예측 읽기 경로 (A, spec 021 · 이슈 #117).

GET /api/forecasts/latest  가장 최근 추론 회차의 굴뚝·물질별 예측 묶음.
계약: specs/a-platform/021-forecast-api/contracts/forecasts-latest.md
원천: 019 ml.decision · ml.prediction(분류 슬롯) · ml.explanation(분류 슬롯 1~3위) ·
      ml.v_decision_outcome(60분 전) · ml.run. RDS는 S3 정본의 복사본이다.

- 판정(단계·규칙)은 저장된 값을 그대로 넘긴다. 여기서 다시 계산하지 않는다.
- 조회는 모두 시각 한 점(물질별 최신, 직전 채점은 그 60분 전)으로 거르고 파이썬 사전으로 합친다.
  큰 조인을 쓰지 않는다(research R2).
- 같은 최신 시각이면 결과를 재사용한다(30분에 한 번 계산).
- 값이 없는 칸은 null. 최근 실측 이력(history_ratio)은 주지 않는다(화면이 /api/day에서 자른다).
- D의 dashboard.py는 고치지 않고 화면 키·지역·캐시·DB 함수만 가져다 쓴다.
"""

import threading
import time
from collections.abc import Sequence
from datetime import datetime, timedelta

from fastapi import APIRouter

from app.auth import CurrentUser
from app.dashboard import (
    DECISION_LATEST_SQL,
    ITEMS,
    KST,
    SHORT,
    STACK_SQL,
    Conn,
    _cached,
    _rows,
    sigungu_of,
    stack_keys,
)
from app.logging_mw import emit

router = APIRouter(prefix="/api")

LATEST_SQL = DECISION_LATEST_SQL  # 물질별 max(measured_at): /api/decisions와 같은 조회
SHAP_TOP = 3
OUTCOME_LAG = timedelta(minutes=60)
CLF_SLOTS = ["nox_clf", "sox_clf"]
STAGE_ORDER = {s: i for i, s in enumerate(("초과", "위험", "경고", "주의", "정상", "판단 보류"))}

DECISION_SQL = """
SELECT d.stack_key, d.item, d.measured_at, d.ratio_pct, d.stage, d.rule,
       d.entry_prob_60m, d.pred_ratio_60m, d.rules_version, d.run_id
FROM unnest(%s::text[], %s::timestamp[]) AS l(item, at)
JOIN ml.decision d ON d.measured_at = l.at AND d.item = l.item
"""
CLF_PRED_SQL = """
SELECT p.stack_key, p.item, p.measured_at, p.model_id,
       (p."values"->>'threshold')::double precision, p.history_cohort
FROM ml.prediction p
WHERE p.measured_at = ANY(%s::timestamp[]) AND p.slot = ANY(%s::text[])
"""
SHAP_SQL = """
SELECT e.stack_key, e.item, e.rank, e.feature, e.value, e.value_unit, e.contribution
FROM ml.explanation e
WHERE e.measured_at = ANY(%s::timestamp[]) AND e.slot = ANY(%s::text[]) AND e.rank <= %s
"""
# 60분 전 판정의 실제 결과 + 그 시각 분류 예측(019·020 채점과 같은 정의).
# 시각 한 점 안에서 PK끼리 1:1로 붙어 행이 늘지 않는다
OUTCOME_SQL = """
SELECT o.stack_key, o.item, p."values"->>'entry_pred_60m', p.stack_key IS NOT NULL,
       o.actual_entry_60m, o.actual_max_ratio_60m
FROM unnest(%s::text[], %s::timestamp[]) AS l(item, at)
JOIN ml.v_decision_outcome o ON o.measured_at = l.at AND o.item = l.item
LEFT JOIN ml.prediction p
  ON p.measured_at = o.measured_at AND p.stack_key = o.stack_key AND p.item = o.item
 AND p.slot = o.item || '_clf'
"""
SITE_INFO_SQL = """
SELECT st.stack_key, si.site_id, si.display_name, si.region_sido, si.region_sigungu, si.address
FROM ref.site si JOIN ref.v_stack st ON st.site_id = si.site_id
"""
RUN_SQL = "SELECT max(finished_at) FROM ml.run WHERE run_id = ANY(%s::text[])"

# 새 회차가 들어온 직후 동시 요청이 각자 다시 계산하지 않게 한 번에 하나만 만든다.
# 캐시가 맞으면 잠금 안에서 사전 조회만 하고 바로 나간다(마이크로초).
# 계산 중에 온 요청은 계산이 끝날 때까지 기다렸다가 같은 결과를 받는다(30분에 한 번).
_build_lock = threading.Lock()

EMPTY = {"as_of": None, "generated_at": None, "rules_version": None, "forecasts": []}


# ── 순수 함수(시험하기 쉽게 DB와 분리) ───────────────────────────────


def r2(x):
    """비율(%)·피처 값: 소수 2자리. 응답 크기를 줄인다(화면은 1자리로 보인다). None은 그대로."""
    return None if x is None else round(float(x), 2)


def r4(x):
    """확률·임계값·기여도: 소수 4자리. None은 그대로."""
    return None if x is None else round(float(x), 4)


def iso_kst(dt: datetime | None) -> str | None:
    """naive(KST)·aware 시각 → 'YYYY-MM-DDTHH:MM:SS'(KST)."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(KST).replace(tzinfo=None)
    return dt.replace(microsecond=0).isoformat()


def region_of(sido: str | None, sigungu: str | None, address: str | None) -> str:
    short = SHORT.get(sido or "", sido or "기타")
    sg = sigungu_of(address, sigungu)
    return short if sg == "기타" else f"{short} {sg}"


def site_info(rows: Sequence[tuple]) -> dict[str, tuple[str, str, str]]:
    """(stack_key, site_id, 이름, 시도, 시군구, 주소) → {stack_key: (site_id, 이름, 지역)}."""
    return {sk: (sid, name, region_of(sido, sg, addr)) for sk, sid, name, sido, sg, addr in rows}


def outcome_of(entry_pred, has_pred: bool, actual_entry: bool | None, actual_max) -> dict | None:
    """60분 전 예측의 결과(data-model.md 표). 그 시각 분류 예측이 없으면 None.
    entry_pred는 정수 1만 참(019 계약). JSON에서 꺼낸 문자열 "1"도 정수 1로 본다."""
    if not has_pred:
        return None
    predicted = entry_pred is not True and str(entry_pred) == "1"
    if actual_entry is None:
        result = "채점 불가"
    elif predicted:
        result = "맞춤" if actual_entry else "헛경보"
    else:
        result = "놓침" if actual_entry else "맞춤"
    return {"predicted_entry": predicted, "actual_max_ratio": r2(actual_max), "result": result}


def build_forecasts(
    decisions: Sequence[tuple],
    clf_preds: Sequence[tuple],
    shaps: Sequence[tuple],
    outcomes: dict[tuple[str, str], dict | None],
    keys: dict[str, tuple[str, str]],
    sites: dict[str, tuple[str, str, str]],
) -> tuple[list[dict], int]:
    """원천 행 → StackForecast 목록(정렬됨), 빠진 굴뚝·물질 수.
    decisions: (stack_key, item, measured_at, ratio, stage, rule, prob, pred, 규칙 버전, run_id)
    clf_preds: (stack_key, item, measured_at, model_id, threshold, history_cohort)
    shaps:     (stack_key, item, rank, feature, value, value_unit, contribution)"""
    pred_by = {(sk, it): (model, thr, cohort) for sk, it, _at, model, thr, cohort in clf_preds}
    shap_by: dict[tuple[str, str], list[tuple]] = {}
    for sk, it, rank, feature, value, unit, contrib in shaps:
        if rank is None or rank > SHAP_TOP or value is None:
            continue
        shap_by.setdefault((sk, it), []).append((rank, feature, value, unit, contrib))

    out: list[dict] = []
    dropped = 0
    for sk, it, at, ratio, stage, rule, prob, pred, _ver, _run in decisions:
        k, site = keys.get(sk), sites.get(sk)
        if k is None or site is None:
            dropped += 1
            continue
        site_id, name, region = site
        model, thr, cohort = pred_by.get((sk, it), (None, None, None))
        out.append(
            {
                "site_id": site_id,
                "stack_no": k[1],
                "stack_key": sk,
                "facility_name": name,
                "region": region,
                "item": it,
                "measured_at": iso_kst(at),
                "ratio_pct": r2(ratio),
                "stage": stage,
                "rule": rule,
                "entry_prob_60m": r4(prob),
                "threshold": r4(thr),
                "pred_ratio_60m": r2(pred),
                "model_id": model,
                "history_cohort": cohort,
                "shap_top3": [
                    {"feature": f, "value": r2(v), "value_unit": u or "", "contribution": r4(c)}
                    for _r, f, v, u, c in sorted(shap_by.get((sk, it), []), key=lambda x: x[0])
                ],
                "last_outcome": outcomes.get((sk, it)),
            }
        )
    out.sort(
        key=lambda r: (
            STAGE_ORDER.get(r["stage"], len(STAGE_ORDER)),
            r["ratio_pct"] is None,
            -(r["ratio_pct"] or 0.0),
            r["site_id"],
            r["stack_no"],
            r["item"],
        )
    )
    return out, dropped


# ── 라우트 ───────────────────────────────────────────────────────


@router.get("/forecasts/latest")
def forecasts_latest(user: CurrentUser, conn: Conn) -> dict:
    """가장 최근 추론 회차의 굴뚝·물질별 예측. 판정이 없으면 빈 묶음(200)."""
    latest = tuple(
        sorted((str(i), t) for i, t in _rows(conn, LATEST_SQL, [list(ITEMS)]) if t is not None)
    )
    if not latest:
        return dict(EMPTY)

    def make():
        start = time.monotonic()
        items = [i for i, _ in latest]
        times = [t for _, t in latest]
        decisions = _rows(conn, DECISION_SQL, [items, times])
        clf_preds = _rows(conn, CLF_PRED_SQL, [times, CLF_SLOTS])
        shaps = _rows(conn, SHAP_SQL, [times, CLF_SLOTS, SHAP_TOP])
        outcomes = {
            (sk, it): outcome_of(entry_pred, has_pred, actual, actual_max)
            for sk, it, entry_pred, has_pred, actual, actual_max in _rows(
                conn, OUTCOME_SQL, [items, [t - OUTCOME_LAG for t in times]]
            )
        }
        keys = stack_keys(_rows(conn, STACK_SQL))
        sites = site_info(_rows(conn, SITE_INFO_SQL))
        rows, dropped = build_forecasts(decisions, clf_preds, shaps, outcomes, keys, sites)
        run_ids = sorted({d[9] for d in decisions})
        finished = _rows(conn, RUN_SQL, [run_ids]) if run_ids else []
        bundle = {
            "as_of": iso_kst(max(times)),
            "generated_at": iso_kst(finished[0][0]) if finished else None,
            "rules_version": ", ".join(sorted({d[8] for d in decisions})) or None,
            "forecasts": rows,
        }
        emit(
            {
                "log_type": "app",
                "event": "forecasts_built",
                "as_of": bundle["as_of"],
                "rows": len(rows),
                "dropped_no_site": dropped,
                "ms": round((time.monotonic() - start) * 1000),
            }
        )
        return bundle

    with _build_lock:
        return _cached("forecasts", latest, 3600, make)
