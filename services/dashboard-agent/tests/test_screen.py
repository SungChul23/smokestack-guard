"""화면과 같은 묶음(app/tools/queries_screen.py, 12-08 C-2): 우선 확인 5곳·경고 목록·상승 추세 알림을 web-v3와 같은 기준으로.

시험 자료(conftest) 마지막 칸 11-12 11:30: 가나에너지 굴뚝 1 NOx 40%·굴뚝 2 NOx 92%(위험), 다라화학 60%, 마바제철 20%, 사아정유 값 없음.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.tools.queries_screen import alert_order, rising_pick, site_states
from app.tools.render import render
from tests.conftest import AS_OF
from tests.test_decisions import _seed, call
from tests.test_orch import OrchBedrock, q, run, tu

S = timedelta(minutes=30)
LAST = datetime(2026, 11, 12, 11, 30)


@pytest.fixture(autouse=True)
def _clean_ml(request):
    yield
    if "pgdb" in request.fixturenames:
        for table in ("ml.explanation", "ml.prediction", "ml.decision", "ml.alert_sent", "ml.run"):
            request.getfixturevalue("pgdb").conn.execute(f"DELETE FROM {table}")


# ── 화면 규칙(순수 함수) ─────────────────────────────────────
def test_site_takes_its_highest_stack_and_alerts_sort_by_grade_then_ratio():
    stacks = [{"site_id": a, "display_name": a, "region_sido": "", "region_sigungu": "", "stack_key": k, "stack_code": k[-1]}
              for a, k in [("가", "가1"), ("가", "가2"), ("나", "나1"), ("다", "다1"), ("라", "라1")]]
    states = site_states(stacks, {"가1": 40.0, "가2": 92.0, "나1": 99.0, "다1": 85.0})  # 라는 값 없음
    by = {s["site_id"]: s for s in states}
    assert by["가"]["ratio"] == 92.0 and by["가"]["stack"] == "2" and by["라"]["grade"] is None
    assert [s["site_id"] for s in alert_order(states)] == ["나", "가", "다"]  # 위험 99 > 위험 92 > 경고 85, 값 없음은 빠진다


def test_rising_compares_the_latest_with_the_first_value_in_six_hours():
    series = {LAST - S * 11: 50.0, LAST - S * 5: 60.0, LAST: 54.0}
    p = rising_pick(series, LAST)
    assert p["prev"] == 50.0 and p["ratio"] == 54.0 and p["delta"] == 4.0 and p["grade"] == "정상"  # 창 안 최고(60)가 아니라 처음 값과 비교


def test_rising_rules_from_the_screen():
    assert rising_pick({LAST - S * 11: 50.0, LAST: 52.9}, LAST) is None  # 3%p 미만
    assert rising_pick({LAST - S * 11: 90.0, LAST: 101.0}, LAST) is None  # 이미 초과는 뺀다
    assert rising_pick({LAST - S * 12: 50.0, LAST: 70.0}, LAST) is None  # 창(12칸) 밖 값과는 견주지 않는다
    assert rising_pick({LAST - S * 11: 50.0, LAST - S * 6: 60.0}, LAST) is None  # 최신 값이 3시간(6칸)보다 오래됐다
    late = rising_pick({LAST - S * 11: 50.0, LAST - S * 2: 58.0}, LAST)  # 마지막 칸이 비어도 6칸 안에서 거슬러 찾는다
    assert late["at"] == LAST - S * 2 and late["delta"] == 8.0


# ── 도구 ────────────────────────────────────────────────────
def test_top5_is_the_screen_priority_list(pgdb):
    r = call(pgdb, "screen", {"scope": "national", "show": "top5"})
    assert r.status == "ok" and r.meta.as_of == AS_OF
    assert [(x["site"], x["stack"], x["grade"], x["ratio_pct"]) for x in r.rows] == [("가나에너지(주)", "굴뚝 2", "위험", 92.0)]
    text = render(r)
    assert "주의 이상 사업장은 1곳(위험 1곳)" in text and "단계 높은 순 → 비율 높은 순" in text


def test_alerts_count_sites_and_ai_separately(pgdb):
    _seed(pgdb, rows=[("S2", "1", "nox", "경고", "model_entry", 72.0, 0.81, None),  # AI 사전 예측(지금 72%) → 다라화학
                      ("S1", "2", "nox", "위험", "model_entry", 92.0, 0.9, None)])  # 이미 90% 이상은 AI 사전 예측으로 세지 않는다
    r = call(pgdb, "screen", {"scope": "national", "show": "alerts"})
    s = r.summary
    assert s["n_alert_sites"] == 1 and s["n_위험"] == 1 and s["n_ai_sites"] == 1 and s["n_alert_or_ai_sites"] == 2
    assert r.rows[0]["ai"] == ""  # 가나에너지는 실측 위험(AI 사전 예측 아님)
    text = render(r)
    assert "AI 사전 예측이 있는 사업장은 1곳" in text and "굴뚝 수가 아닙니다" in text


def test_rising_on_flat_data_says_none_with_the_rule(pgdb):
    r = call(pgdb, "screen", {"scope": "national", "show": "rising"})
    assert r.status == "empty" and r.summary["n_matched"] == 0
    assert "3%p 이상 오른 곳(초과 제외)은 없습니다" in render(r)


def test_data_agent_calls_screen(pgdb, monkeypatch):
    monkeypatch.setenv("AGENT_ORCH", "1")
    monkeypatch.setenv("AGENT_SPLIT", "1")
    bd = OrchBedrock(route=[[tu("route", d=["data"])]], data=[[q("screen", scope="national", show="top5")]])
    out = run(pgdb, bd, "우선 확인 5곳 어디야?")
    assert out["status"] == "ok" and out["results"][0]["tool"] == "screen" and "가나에너지(주) 굴뚝 2" in out["text"]
