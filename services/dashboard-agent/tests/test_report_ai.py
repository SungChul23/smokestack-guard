"""리포트 PDF의 AI 요약(spec 322 AI 자리, 2026-12-04): 10초 상한, 숫자 확인, 예측은 판정 표에서."""

from __future__ import annotations

import json
import time
from datetime import datetime

import pytest

from app.report_ai import facts, summarize, unknown_numbers
from tests.conftest import stack_key
from tests.test_decisions import T, _seed

NOW = datetime(2026, 11, 12, 11, 40)


@pytest.fixture(autouse=True)
def _clean_ml(request):
    yield
    if "pgdb" in request.fixturenames:
        c = request.getfixturevalue("pgdb").conn
        for table in ("ml.explanation", "ml.prediction", "ml.decision", "ml.alert_sent", "ml.run"):
            c.execute(f"DELETE FROM {table}")


def payload():
    return {"target": "가나에너지(주)", "period_label": "2026-11-11(수) 하루", "as_of": "2026-11-12 11:30",
            "reception": {"nox": 94.8, "sox": 100.0}, "change": {"nox": {"exceed_now": 2, "exceed_prev": 0}},
            "rows": [{"stack_key": stack_key("S1", "1"), "subject": "가나에너지(주) 굴뚝 1", "nox_max": 60.0, "nox_limit": 50.0, "nox_exceed": 2, "nox_rate": 89.6,
                      "sox_max": 5.0, "sox_limit": 100.0, "sox_exceed": 0, "sox_rate": 100.0}]}


class Model:
    def __init__(self, text=None, sleep=0.0, error=None):
        self.text, self.sleep, self.error, self.calls = text, sleep, error, []

    def converse(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        time.sleep(self.sleep)
        return {"output": {"message": {"content": [{"text": self.text}]}}, "usage": {"inputTokens": 600, "outputTokens": 200}}


def test_facts_precompute_ratio_diff_and_probability(pgdb):
    _seed(pgdb, at=T)
    from app.report_ai import latest_decisions

    dec = latest_decisions(pgdb, [stack_key("S1", "1")])
    f = facts(payload(), dec)
    assert "허용기준의 120%" in f and "전날보다 2칸 많음" in f and "60분 안 진입 확률 64%" in f and "AI 판정 경고" in f


def test_unknown_numbers_catch_invented_values():
    src = "NOx 초과 2칸 (전날 0칸) · 가나에너지(주) 굴뚝 1 · 2026-11-11"
    assert unknown_numbers("굴뚝 1에서 초과 2칸이 났습니다(11월 11일).", src) == []
    assert unknown_numbers("한계의 77.1%에 도달했습니다.", src) == ["77.1"]


def test_ok_summary_and_forecasts_from_decisions(pgdb):
    _seed(pgdb, at=T)
    m = Model(json.dumps({"summary": "가나에너지(주) 굴뚝 1은 NOx 초과 2칸이 있었고 AI 판정 경고입니다. 수신률은 94.8%입니다."}, ensure_ascii=False))
    out = summarize(payload(), pgdb, m, "global.anthropic.claude-haiku-4-5", NOW)
    assert out["status"] == "ok" and "경고" in out["summary"]
    f = out["forecasts"][stack_key("S1", "1")]
    assert f["prob"] == 0.64 and "경고" in f["reason"]  # 예측은 모델이 아니라 판정 표
    assert "toolConfig" not in m.calls[0]


def test_invented_number_is_dropped_but_forecasts_stay(pgdb):
    _seed(pgdb, at=T)
    m = Model(json.dumps({"summary": "최고값이 한계의 77.1%입니다."}))
    out = summarize(payload(), pgdb, m, "m", NOW)
    assert out["status"] == "failed" and out["summary"] == "" and out["error"] == "숫자 확인 실패" and out["forecasts"]


@pytest.mark.parametrize("model,err", [(Model(error=TimeoutError("read")), "모델 호출 실패"), (Model(text="요약입니다"), "응답 형식 오류")])
def test_model_failures_leave_the_box_blank(pgdb, model, err):
    out = summarize(payload(), pgdb, model, "m", NOW)
    assert out["status"] == "failed" and err in out["error"]


def test_slow_model_is_cut_at_the_time_limit(pgdb, monkeypatch):
    import app.report_ai as ra

    monkeypatch.setattr(ra, "TIMEOUT_S", 0.2)
    t0 = time.perf_counter()
    out = summarize(payload(), pgdb, Model(text='{"summary": "x"}', sleep=1.0), "m", NOW)
    assert out["status"] == "failed" and "초 안에" in out["error"] and time.perf_counter() - t0 < 0.9


def test_route_returns_the_pdf_shape(pgdb):
    from fastapi.testclient import TestClient

    from app.auth import require_member
    from app.db import get_conn
    from app.main import app, get_bedrock

    app.dependency_overrides[require_member] = lambda: {"sub": "local-dev", "username": "d"}
    app.dependency_overrides[get_conn] = lambda: pgdb.conn
    app.dependency_overrides[get_bedrock] = lambda: Model(json.dumps({"summary": "가나에너지(주) 굴뚝 1은 NOx 초과 2칸입니다."}, ensure_ascii=False))
    try:
        b = TestClient(app).post("/agent/report/ai", json=payload()).json()
        assert b["status"] == "ok" and set(b) >= {"summary", "forecasts", "model", "generated_at", "target", "error"} and not any(k.startswith("_") for k in b)
    finally:
        app.dependency_overrides.clear()
