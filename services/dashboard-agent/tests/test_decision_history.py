"""AI 판정 이력·예측 대 실측(app/tools/queries_ml_history.py, 12-09): 판정 표는 30분마다 쌓인다."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.tools.render import render
from tests.conftest import AS_OF
from tests.test_decisions import _seed, call

T0 = AS_OF - timedelta(hours=3)


@pytest.fixture(autouse=True)
def _clean_ml(request):
    yield
    if "pgdb" in request.fixturenames:
        for table in ("ml.explanation", "ml.prediction", "ml.decision", "ml.alert_sent", "ml.run"):
            request.getfixturevalue("pgdb").conn.execute(f"DELETE FROM {table}")


def _series(pgdb, stages):
    """가나에너지 굴뚝 1 NOx: 30분마다 (단계, 규칙, 비율)."""
    for i, (stage, rule, ratio) in enumerate(stages):
        _seed(pgdb, at=T0 + timedelta(minutes=30 * i), rows=[("S1", "1", "nox", stage, rule, ratio, 0.6 if rule == "model_entry" else 0.1, None)], explain=False)


def test_history_says_since_when_how_many_times_and_the_last_change(pgdb):
    _series(pgdb, [("정상", "normal", 40.0), ("경고", "model_entry", 75.0), ("경고", "model_entry", 78.0), ("정상", "normal", 50.0), ("주의", "current_caution", 72.0), ("주의", "current_caution", 74.0)])
    r = call(pgdb, "decision_status", {"scope": "stack_named", "name": "가나에너지(주) 굴뚝 1", "pollutant": "nox", "view": "history", "period": "today"})
    x = r.rows[0]
    assert r.tool == "decision_history" and x["stage"] == "주의" and x["since"] == T0 + timedelta(minutes=120) and x["n_alert_starts"] == 2 and x["n_ai_starts"] == 1
    assert x["changed"] == "정상 → 주의" and "주의 이상이 2번, AI 사전 예측이 1번 시작" in render(r)


def test_check_puts_each_prediction_beside_the_next_hour(pgdb):
    # 08:30 판정: AI 사전 예측(진입 예상) — 그 뒤 60분 실측(가나 1번 NOx 40%)은 위험 아님 → 헛예측
    _series(pgdb, [("경고", "model_entry", 75.0)])
    r = call(pgdb, "decision_status", {"scope": "stack_named", "name": "가나에너지(주) 굴뚝 1", "pollutant": "nox", "view": "check", "period": "today"})
    x = r.rows[0]
    assert r.tool == "decision_check" and x["verdict"] == "헛예측" and x["max_after"] == 40.0 and r.summary["n_헛예측"] == 1
    assert "헛예측 1" in render(r) and "빗나간 원인은 이 자료로 알 수 없습니다" in render(r)
