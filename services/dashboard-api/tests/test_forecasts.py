"""AI 예측 읽기 경로 GET /api/forecasts/latest (A, spec 021). DB는 가짜 연결로 대신한다."""

import gzip
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import dashboard, forecasts
from app.db import get_conn
from app.main import app
from tests.test_auth import cognito as _cognito  # noqa: F401  (autouse 픽스처)
from tests.test_auth import token

T = datetime(2026, 12, 8, 16, 30)
client = TestClient(app)


def member(**over):
    return {"Authorization": f"Bearer {token(**{'cognito:groups': ['members']} | over)}"}


# 굴뚝 (stack_key, site_id, code)
# 같은 사업장·번호 겹침(PV-17:1, PV-17:1-2), 사업장 정보 없는 굴뚝(x)
STACKS = [
    ("울산광역시|온산그린에너지(주)|1", "PV-17", "1"),
    ("울산광역시|온산그린에너지(주)|1b", "PV-17", "1"),
    ("강원특별자치도|동해화력발전(주)|1", "PV-02", "1"),
    ("x|사업장없음|9", "PV-99", "9"),
]
SITES = [  # (stack_key, site_id, 이름, 시도, 시군구, 주소)
    ("울산광역시|온산그린에너지(주)|1", "PV-17", "온산그린에너지(주)", "울산광역시", "울주군", ""),
    ("울산광역시|온산그린에너지(주)|1b", "PV-17", "온산그린에너지(주)", "울산광역시", "울주군", ""),
    (
        "강원특별자치도|동해화력발전(주)|1",
        "PV-02",
        "동해화력발전(주)",
        "강원특별자치도",
        None,
        "강원특별자치도 동해시 공단해안로 52",
    ),
]
ONSAN = "울산광역시|온산그린에너지(주)|1"
DONGHAE = "강원특별자치도|동해화력발전(주)|1"


def dec(stack, item, ratio, stage, rule, prob=None, pred=None, t=T, run="r1", ver="v2"):
    """DECISION_SQL 행: stack_key, item, measured_at, ratio, stage, rule,
    prob, pred, 규칙 버전, run_id"""
    return (stack, item, t, ratio, stage, rule, prob, pred, ver, run)


def pred(stack, item, model="N5.2-C", thr=0.481, cohort="complete", t=T):
    """CLF_PRED_SQL 행: stack_key, item, measured_at, model_id, threshold, history_cohort"""
    return (stack, item, t, model, thr, cohort)


def shap(stack, item, rank, feature, value=1.0, unit="%p", contrib=0.5):
    """SHAP_SQL 행: stack_key, item, rank, feature, value, value_unit, contribution"""
    return (stack, item, rank, feature, value, unit, contrib)


def keys():
    return dashboard.stack_keys(STACKS)


def sites():
    return forecasts.site_info(SITES)


# ── 순수 함수 ────────────────────────────────────────────────────


def test_iso_kst_and_region():
    assert forecasts.iso_kst(T) == "2026-12-08T16:30:00"
    assert forecasts.iso_kst(None) is None
    aware = datetime(2026, 12, 8, 7, 52, 41, tzinfo=UTC)  # timestamptz → KST
    assert forecasts.iso_kst(aware) == "2026-12-08T16:52:41"
    assert forecasts.region_of("울산광역시", "울주군", "") == "울산 울주군"
    assert (
        forecasts.region_of("강원특별자치도", None, "강원특별자치도 동해시 공단해안로 52")
        == "강원 동해시"
    )
    assert forecasts.region_of("경기도", None, "") == "경기"  # 시군구를 모르면 시도만


def test_build_fills_contract_fields_and_keeps_nulls():
    rows, dropped = forecasts.build_forecasts(
        [
            dec(ONSAN, "nox", 72.4, "경고", "model_entry", 0.62, 84.1),
            dec(ONSAN, "sox", None, "판단 보류", "observation_invalid"),
        ],
        [pred(ONSAN, "nox")],
        [
            shap(ONSAN, "nox", 3, "ratio_rolling_max_3h", 81.0, "%", -0.12),
            shap(ONSAN, "nox", 1, "ratio_slope_3h", 3.1, "%p", 0.84),
            shap(ONSAN, "nox", 2, "headroom_pct", 17.6, None, 0.41),
            shap(ONSAN, "nox", 4, "ratio_pct", 72.4),  # 3위 밖은 버린다
        ],
        {},
        keys(),
        sites(),
    )
    assert dropped == 0
    nox, sox = rows[0], rows[1]  # 경고가 판단 보류보다 앞
    assert nox == {
        "site_id": "PV-17",
        "stack_no": "1",
        "stack_key": ONSAN,
        "facility_name": "온산그린에너지(주)",
        "region": "울산 울주군",
        "item": "nox",
        "measured_at": "2026-12-08T16:30:00",
        "ratio_pct": 72.4,
        "stage": "경고",
        "rule": "model_entry",
        "entry_prob_60m": 0.62,
        "threshold": 0.481,
        "pred_ratio_60m": 84.1,
        "model_id": "N5.2-C",
        "history_cohort": "complete",
        "shap_top3": [
            {"feature": "ratio_slope_3h", "value": 3.1, "value_unit": "%p", "contribution": 0.84},
            {"feature": "headroom_pct", "value": 17.6, "value_unit": "", "contribution": 0.41},
            {
                "feature": "ratio_rolling_max_3h",
                "value": 81.0,
                "value_unit": "%",
                "contribution": -0.12,
            },
        ],
        "last_outcome": None,
    }
    assert "history_ratio" not in nox  # 화면이 /api/day에서 채운다 (research R7)
    assert sox["stage"] == "판단 보류" and sox["rule"] == "observation_invalid"
    assert sox["ratio_pct"] is None and sox["entry_prob_60m"] is None and sox["shap_top3"] == []


def test_shap_without_value_is_dropped():
    rows, _ = forecasts.build_forecasts(
        [dec(ONSAN, "nox", 50.0, "정상", "normal", 0.1, 52.0)],
        [pred(ONSAN, "nox")],
        [
            shap(ONSAN, "nox", 1, "ratio_slope_3h", None),
            shap(ONSAN, "nox", 2, "headroom_pct", 40.0),
        ],
        {},
        keys(),
        sites(),
    )
    assert [s["feature"] for s in rows[0]["shap_top3"]] == ["headroom_pct"]


def test_screen_keys_and_dropped_stacks():
    rows, dropped = forecasts.build_forecasts(
        [
            dec(ONSAN, "nox", 60.0, "정상", "normal"),
            dec("울산광역시|온산그린에너지(주)|1b", "nox", 61.0, "정상", "normal"),
            dec(DONGHAE, "sox", 108.0, "초과", "current_exceed"),
            dec("x|사업장없음|9", "nox", 99.0, "위험", "current_danger"),  # 사업장 정보 없음
            dec("모르는|굴뚝|0", "nox", 99.0, "위험", "current_danger"),  # 화면 키 없음
        ],
        [],
        [],
        {},
        keys(),
        sites(),
    )
    assert dropped == 2
    got = {(r["site_id"], r["stack_no"], r["item"]): r for r in rows}
    assert set(got) == {("PV-17", "1", "nox"), ("PV-17", "1-2", "nox"), ("PV-02", "1", "sox")}
    assert got[("PV-02", "1", "sox")]["region"] == "강원 동해시"


def test_sort_by_stage_then_ratio():
    rows, _ = forecasts.build_forecasts(
        [
            dec(ONSAN, "nox", None, "판단 보류", "observation_invalid"),
            dec(ONSAN, "sox", 55.0, "정상", "normal"),
            dec(DONGHAE, "nox", 78.0, "경고", "model_entry", 0.7),
            dec(DONGHAE, "sox", 108.0, "초과", "current_exceed"),
            dec("울산광역시|온산그린에너지(주)|1b", "nox", 85.0, "경고", "current_warn"),
            dec("울산광역시|온산그린에너지(주)|1b", "sox", None, "경고", "model_entry", 0.5),
        ],
        [],
        [],
        {},
        keys(),
        sites(),
    )
    order = [(r["stage"], r["ratio_pct"]) for r in rows]
    assert order == [
        ("초과", 108.0),
        ("경고", 85.0),
        ("경고", 78.0),
        ("경고", None),
        ("정상", 55.0),
        ("판단 보류", None),
    ]
    assert len({(r["site_id"], r["stack_no"], r["item"]) for r in rows}) == len(rows)


def test_missing_classifier_prediction_leaves_model_fields_null():
    rows, _ = forecasts.build_forecasts(
        [
            dec(ONSAN, "nox", 70.0, "주의", "current_caution", None, 73.5),
            dec(ONSAN, "sox", 40.0, "정상", "normal", 0.1, 41.2),
        ],
        [pred(ONSAN, "sox", "S5.1-C", 0.305, "partial")],
        [],
        {},
        keys(),
        sites(),
    )
    by = {r["item"]: r for r in rows}
    assert by["nox"]["threshold"] is None and by["nox"]["model_id"] is None
    assert by["nox"]["history_cohort"] is None and by["nox"]["shap_top3"] == []
    assert by["nox"]["pred_ratio_60m"] == 73.5  # 회귀 값은 판정 그대로(변환 없음)
    assert by["sox"]["model_id"] == "S5.1-C" and by["sox"]["history_cohort"] == "partial"
    assert by["sox"]["pred_ratio_60m"] == 41.2


# ── 직전 채점 (US3) ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "entry_pred,has_pred,actual,want",
    [
        (1, True, True, "맞춤"),
        (0, True, False, "맞춤"),
        (0, True, True, "놓침"),
        (1, True, False, "헛경보"),
        (1, True, None, "채점 불가"),
        (0, True, None, "채점 불가"),
        ("1", True, True, "맞춤"),  # JSON에서 꺼낸 문자열 "1"은 정수 1
        ("1.0", True, True, "놓침"),  # 정수 1만 참 (019 계약)
        ("true", True, True, "놓침"),
        (None, True, True, "놓침"),
    ],
)
def test_outcome_table(entry_pred, has_pred, actual, want):
    o = forecasts.outcome_of(entry_pred, has_pred, actual, 93.2)
    assert o["result"] == want and o["actual_max_ratio"] == 93.2
    assert o["predicted_entry"] is (entry_pred in (1, "1"))


def test_outcome_without_classifier_prediction_is_none():
    assert forecasts.outcome_of(None, False, True, 95.0) is None


def test_last_outcome_attached_by_stack_and_item():
    outcomes = {(ONSAN, "nox"): forecasts.outcome_of(1, True, True, 93.2)}
    rows, _ = forecasts.build_forecasts(
        [
            dec(ONSAN, "nox", 80.0, "경고", "current_warn"),
            dec(ONSAN, "sox", 30.0, "정상", "normal"),
        ],
        [],
        [],
        outcomes,
        keys(),
        sites(),
    )
    by = {r["item"]: r for r in rows}
    assert by["nox"]["last_outcome"] == {
        "predicted_entry": True,
        "actual_max_ratio": 93.2,
        "result": "맞춤",
    }
    assert by["sox"]["last_outcome"] is None


# ── 라우트 ───────────────────────────────────────────────────────


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class FakeConn:
    """SQL 안의 표시 문자열로 응답을 고른다."""

    def __init__(self, tables):
        self.tables = tables
        self.sql: list[str] = []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.sql.append(s)
        for mark, name in (
            ("SELECT max(d.measured_at) FROM ml.decision d", "latest"),
            ("FROM ref.v_stack v WHERE", "stacks"),
            ("FROM ref.site si", "sites"),
            ("JOIN ml.v_decision_outcome o", "outcomes"),
            ("JOIN ml.decision d", "decisions"),
            ("FROM ml.prediction p", "preds"),
            ("FROM ml.explanation e", "shaps"),
            ("FROM ml.run", "run"),
        ):
            if mark in s:
                return FakeResult(self.tables.get(name, []))
        return FakeResult([])

    def count(self, mark):
        return sum(mark in s for s in self.sql)


def tables(t=T):
    return {
        "latest": [("nox", t), ("sox", t - timedelta(minutes=30))],
        "stacks": STACKS,
        "sites": SITES,
        "decisions": [
            dec(ONSAN, "nox", 72.4, "경고", "model_entry", 0.62, 84.1, t),
            dec(
                DONGHAE,
                "sox",
                108.0,
                "초과",
                "current_exceed",
                None,
                110.0,
                t - timedelta(minutes=30),
                "r0",
            ),
        ],
        "preds": [pred(ONSAN, "nox", t=t)],
        "shaps": [shap(ONSAN, "nox", 1, "ratio_slope_3h", 3.1, "%p", 0.84)],
        "outcomes": [(ONSAN, "nox", "0", True, True, 91.0)],
        "run": [(datetime(2026, 12, 8, 7, 52, 41, tzinfo=UTC),)],
    }


@pytest.fixture
def conn():
    dashboard._cache.clear()
    c = FakeConn(tables())
    app.dependency_overrides[get_conn] = lambda: c
    yield c
    app.dependency_overrides.clear()
    dashboard._cache.clear()


def test_route_needs_login_and_membership(conn):
    assert client.get("/api/forecasts/latest").status_code == 401
    r = client.get("/api/forecasts/latest", headers={"Authorization": f"Bearer {token()}"})
    assert r.status_code == 403


def test_route_returns_bundle(conn):
    r = client.get("/api/forecasts/latest", headers=member())
    assert r.status_code == 200
    b = r.json()
    assert b["as_of"] == "2026-12-08T16:30:00"  # 물질별 최신 중 늦은 쪽
    assert b["generated_at"] == "2026-12-08T16:52:41"
    assert b["rules_version"] == "v2"
    assert [(f["item"], f["stage"]) for f in b["forecasts"]] == [("sox", "초과"), ("nox", "경고")]
    nox = b["forecasts"][1]
    assert nox["threshold"] == 0.481 and nox["shap_top3"][0]["feature"] == "ratio_slope_3h"
    assert nox["last_outcome"] == {
        "predicted_entry": False,
        "actual_max_ratio": 91.0,
        "result": "놓침",
    }
    assert b["forecasts"][0]["measured_at"] == "2026-12-08T16:00:00"  # 물질마다 그 물질의 최신 시각


def test_route_without_decisions_is_empty_bundle(conn):
    conn.tables["latest"] = [("nox", None), ("sox", None)]
    r = client.get("/api/forecasts/latest", headers=member())
    assert r.status_code == 200
    assert r.json() == {"as_of": None, "generated_at": None, "rules_version": None, "forecasts": []}
    assert conn.count("JOIN ml.decision d") == 0  # 최신 시각 확인 하나만


def test_route_is_cached_while_latest_is_the_same(conn):
    for _ in range(3):
        client.get("/api/forecasts/latest", headers=member())
    assert conn.count("JOIN ml.decision d") == 1
    conn.tables["latest"] = [("nox", T + timedelta(minutes=30)), ("sox", T)]
    client.get("/api/forecasts/latest", headers=member())
    assert conn.count("JOIN ml.decision d") == 2


def test_concurrent_requests_build_once(conn):
    """새 회차 직후 8개 요청이 동시에 와도 무거운 조회는 한 번만 돈다."""
    slow = conn.execute
    lock = threading.Lock()

    def execute(sql, params=()):
        if "JOIN ml.decision d" in sql:
            time.sleep(0.05)  # 계산이 걸리는 동안 다른 요청이 들어오게
        with lock:
            return slow(sql, params)

    conn.execute = execute
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: forecasts.forecasts_latest({"sub": "u"}, conn), range(8)))
    assert conn.count("JOIN ml.decision d") == 1
    assert all(g is got[0] for g in got)  # 모두 같은 결과


def test_route_queries_filter_on_one_time_point(conn):
    client.get("/api/forecasts/latest", headers=member())
    data_sql = [s for s in conn.sql if "FROM ml." in s or "JOIN ml." in s]
    assert all("measured_at" in s or "FROM ml.run" in s for s in data_sql)


def test_response_is_gzipped_and_small():
    """4,000행 회차(값은 난수 — 실제처럼 잘 안 눌리게)를 압축하면 300KB 이하 (SC-004 추정).
    소수 자리를 줄이지 않으면 약 540KB였다(2026-12-08 측정)."""
    rnd = random.Random(1)
    feats = [
        "ratio_slope_3h",
        "headroom_pct",
        "ratio_rolling_max_3h",
        "ratio_pct",
        "ratio_diff_30m",
    ]
    stacks, sites_rows, decs, preds_, shaps_, outs = [], [], [], [], [], {}
    for i in range(2000):
        sk = f"경기도|사업장{i}(주)|{i % 5 + 1}"
        stacks.append((sk, f"S{i}", str(i % 5 + 1)))
        sites_rows.append((sk, f"S{i}", f"사업장{i}(주)", "경기도", "화성시", ""))
        for item, model in (("nox", "N5.2-C"), ("sox", "S5.1-C")):
            ratio = rnd.uniform(5, 110)
            decs.append(
                dec(sk, item, ratio, "정상", "normal", rnd.random(), ratio + rnd.uniform(-5, 5))
            )
            preds_.append(pred(sk, item, model))
            for r, f in enumerate(rnd.sample(feats, 3), 1):
                shaps_.append(shap(sk, item, r, f, rnd.uniform(-10, 100), "%p", rnd.uniform(-2, 2)))
            outs[(sk, item)] = forecasts.outcome_of(
                rnd.choice([0, 1]), True, rnd.choice([True, False, None]), rnd.uniform(0, 120)
            )
    rows, _ = forecasts.build_forecasts(
        decs, preds_, shaps_, outs, dashboard.stack_keys(stacks), forecasts.site_info(sites_rows)
    )
    body = json.dumps({"forecasts": rows}, ensure_ascii=False).encode()
    assert len(rows) == 4000
    assert len(gzip.compress(body)) < 300_000
