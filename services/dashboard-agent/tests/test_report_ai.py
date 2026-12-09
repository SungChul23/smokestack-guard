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
        for table in ("ml.explanation", "ml.prediction", "ml.decision", "ml.alert_sent", "ml.run", "app.report_ai_cache"):
            c.execute(f"DELETE FROM {table}")


def payload(past: bool = False):
    """past=False: 진행 중인 기간으로 보낸다(예측을 넣는 최신 리포트). past=True: 끝난 기간(12-09: 예측 없이 요약만, 기준 시각과 상관없이 저장)."""
    return {"target": "가나에너지(주)", "period_label": "2026-11-11(수) 하루", "as_of": "2026-11-12T11:30:00", "in_progress": not past,
            "period_start": "2026-11-11T00:00:00", "period_end": "2026-11-12T00:00:00",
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
    assert "허용기준의 120%" in f and "직전 기간보다 2칸 많음" in f and "60분 안 위험 진입 점수 64%(모델 참고)" in f and "확률" not in f and "AI 판정 경고(11-12 11:00 판정" in f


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


def test_facts_add_flow_gaps_and_prior_from_obs(pgdb):
    """12-07 운영: AI 요약이 카드 숫자만 되읽었다 → 기간이 오면 서버가 흐름·끊김·직전 비교를 계산해 넣는다(비율은 내림)."""
    _seed(pgdb, at=T)
    m = Model(json.dumps({"summary": "NOx는 12:30~13:00에 초과가 몰렸습니다."}, ensure_ascii=False))
    out = summarize(payload(), pgdb, m, "m", NOW)
    src = m.calls[0]["messages"][0]["content"][0]["text"]
    assert "[흐름] NOx 구간별 최고(기준 대비): 00:00~04:00 40% → 04:00~08:00 40% → 08:00~12:00 40% → 12:00~16:00 120% → 16:00~20:00 40% → 20:00~24:00 40% (4번째 구간만 높음)" in src
    assert "[흐름] NOx 초과 2칸(초과 시각 12:30~13:00), 근접(90~100%) 0칸" in src
    assert "[끊김] NOx 값 없는 칸 5칸(2.5시간), 끊김 2번, 가장 긴 끊김 1.5시간 · 직전 기간 값 없는 시간 0시간" in src
    assert "[비교] NOx 직전 기간 최고(기준 대비) 40%, 이번 기간 120%" in src
    assert "[흐름] SOx 기준 대비 범위 5%로 같음, 마지막 값 23:30 5% (기간 최고와 같음)" in src
    assert "코드 규칙으로는 쓸 수 없는 것" in m.calls[0]["system"][0]["text"] and out["status"] == "ok"


def test_ratio_and_reception_are_floored_like_the_card():
    p = payload()
    p["rows"][0].update(nox_max=76.2, nox_limit=110.5, nox_rate=89.58)
    f = facts(p, {})
    assert "허용기준의 68%" in f and "수신률 89.5%" in f and "68.9" not in f and "89.6" not in f


def test_held_judgment_hides_prediction_and_shows_its_time(pgdb):
    """12-07 운영: '판단 불가'와 '예상 최고 117%'가 함께 나왔다 → 판단 보류면 확률·예상 최고를 비우고, 판정 시각을 적는다."""
    _seed(pgdb, at=T)
    k = stack_key("S1", "1")
    pgdb.conn.execute("UPDATE ml.decision SET stage = '판단 보류', rule = 'insufficient_history', pred_ratio_60m = 117 WHERE stack_key = %s", [k])
    out = summarize(payload(), pgdb, Model(error=TimeoutError("x")), "m", NOW)
    f = out["forecasts"][k]
    assert f["prob"] is None and f["peak_pct"] is None and "11-12 11:00 판정" in f["reason"]
    assert out["target"] == "다음 60분(11-12 11:00 AI 판정 기준)"
    src = facts(payload(), __import__("app.report_ai", fromlist=["x"]).latest_decisions(pgdb, [k]))
    assert "AI 판정 판단 보류(11-12 11:00 판정, 리포트 기간 뒤의 판정, 이유: 판정에 필요한 이력이 부족함, 예측값 없음)" in src and "진입 점수" not in src


def test_without_period_it_falls_back_to_card_numbers(pgdb):
    p = payload()
    del p["period_start"], p["period_end"]
    m = Model(json.dumps({"summary": "초과 2칸입니다."}, ensure_ascii=False))
    summarize(p, pgdb, m, "m", NOW)
    assert "[흐름]" not in m.calls[0]["messages"][0]["content"][0]["text"]


def test_same_report_twice_reuses_the_saved_summary(pgdb):
    """12-07: PDF를 다시 뽑을 때마다 모델을 불렀다 → 같은 리포트·같은 판정이면 저장한 요약(호출 없음)."""
    _seed(pgdb, at=T)
    m = Model(json.dumps({"summary": "가나에너지(주) 굴뚝 1은 NOx 초과 2칸입니다."}, ensure_ascii=False))
    first = summarize(payload(), pgdb, m, "m", NOW)
    again = summarize(payload(), pgdb, m, "m", NOW)
    assert len(m.calls) == 1 and again["cached"] is True and again["summary"] == first["summary"] and again["forecasts"] == {k: dict(v) for k, v in first["forecasts"].items()}
    other = payload()
    other["as_of"] = "2026-11-12T12:00:00"  # 진행 중 기간에 자료가 더 들어옴 → 다른 리포트
    summarize(other, pgdb, m, "m", NOW)
    assert len(m.calls) == 2


def test_a_new_judgment_or_a_failed_summary_is_not_reused(pgdb):
    _seed(pgdb, at=T)
    bad = Model(json.dumps({"summary": "한계의 77.1%입니다."}))
    summarize(payload(), pgdb, bad, "m", NOW)
    good = Model(json.dumps({"summary": "NOx 초과 2칸입니다."}, ensure_ascii=False))
    assert summarize(payload(), pgdb, good, "m", NOW)["status"] == "ok" and len(good.calls) == 1  # 실패는 저장하지 않는다
    pgdb.conn.execute("UPDATE ml.decision SET stage = '위험'")
    summarize(payload(), pgdb, good, "m", NOW)
    assert len(good.calls) == 2  # 판정이 바뀌면 새로 만든다



def test_already_in_risk_has_no_score_only_the_measured_ratio(pgdb):
    """12-09: 판정 때 이미 90% 이상이면 진입 예측 대상이 아니다 → 점수·예상 최고를 비우고 실측을 적는다(화면 isAlreadyInRisk와 같다). 등급(높음·보통·낮음)은 없다."""
    _seed(pgdb, at=T)
    k = stack_key("S1", "1")
    pgdb.conn.execute("UPDATE ml.decision SET stage = '위험', ratio_pct = 95.0 WHERE stack_key = %s AND item = 'nox'", [k])
    out = summarize(payload(), pgdb, Model(error=TimeoutError("x")), "m", NOW)
    f = out["forecasts"][k]
    assert f["prob"] is None and f["peak_pct"] is None and "이미 기준의 95%" in f["reason"] and "진입 예측 대상이 아님" in f["reason"]
    assert set(f) == {"prob", "peak_pct", "window", "reason"}  # 등급 칸 없음
    src = facts(payload(), __import__("app.report_ai", fromlist=["x"]).latest_decisions(pgdb, [k]))
    assert "이미 기준의 95%라 진입 예측 대상 아님" in src and "진입 점수" not in src


def test_past_report_has_no_forecasts_and_reuses_the_summary_whenever_downloaded(pgdb):
    """12-09 결정: AI 예측(다음 60분)은 최신 리포트에만. 끝난 기간은 예측 칸을 비우고(판정을 읽지 않음), 요약은 변하지 않으니
    나중에 다시 뽑아도(기준 시각·판정이 바뀌어도) 저장한 것을 쓴다."""
    _seed(pgdb, at=T)
    m = Model(json.dumps({"summary": "가나에너지(주) 굴뚝 1은 NOx 초과 2칸이 낮 시간에 있었습니다."}, ensure_ascii=False))
    first = summarize(payload(past=True), pgdb, m, "m", NOW)
    assert first["status"] == "ok" and first["forecasts"] == {} and first["target"] == "" and "지난 기간 리포트라" in first["forecast_note"]
    sent = m.calls[0]["messages"][0]["content"][0]["text"]
    assert "AI 판정" not in sent and "기준 시각" not in sent  # 요약 재료에도 판정·기준 시각이 없다
    later = payload(past=True)
    later["as_of"] = "2026-11-13T09:00:00"  # 다음 날 다시 내려받음
    pgdb.conn.execute("UPDATE ml.decision SET stage = '위험'")  # 판정도 새로 나옴
    again = summarize(later, pgdb, m, "m", NOW)
    assert len(m.calls) == 1 and again["cached"] is True and again["summary"] == first["summary"] and again["forecasts"] == {}


def test_past_or_not_without_the_flag_comes_from_the_period_end():
    from app.report_ai import is_past

    p = {k: v for k, v in payload().items() if k != "in_progress"}
    assert is_past(p) is True  # 기간 끝 11-12 00:00 ≤ 마지막 칸 11:30
    p["period_end"] = "2026-11-12T12:00:00"
    assert is_past(p) is False  # 오늘 현재까지(기간 끝이 마지막 칸 뒤)


def test_other_items_go_to_the_basic_line_and_the_facts_and_units_follow_the_items(pgdb):
    """12-09 결정(가): 표에 넣지 않은 물질은 코드가 기본 요약 한 줄로 늘 쓰고(AI가 실패해도), AI 재료에도 넣는다. 단위는 표시 물질을 따른다."""
    p = payload(past=True)
    p["items"] = [{"id": "nox", "label": "NOx", "unit": "ppm"}, {"id": "tsp", "label": "먼지(TSP)", "unit": "mg/Sm³"}]
    p["rows"][0].update({"tsp_max": 10.0, "tsp_limit": 20.0, "tsp_exceed": 0, "tsp_rate": 100.0})
    p["other_items"] = {"hcl": {"label": "HCl", "unit": "ppm", "n_stacks": 1, "exceed_slots": 2, "exceed_stacks": 1, "exceed_top": [{"subject": "가나에너지(주) 굴뚝 1", "slots": 2}],
                                "near_slots": 0, "top_pct": 120.0, "top_subject": "가나에너지(주) 굴뚝 1", "rate": 100.0}}
    out = summarize(p, pgdb, Model(error=TimeoutError("x")), "m", NOW)
    assert out["status"] == "failed" and out["basic"] == ["표에 넣지 않은 물질: HCl 초과 2칸(굴뚝 1곳, 가장 많은 곳 가나에너지(주) 굴뚝 1)."]
    src = facts(p, {})
    assert "먼지(TSP) 최고 10 mg/Sm³(허용기준의 50%)" in src and "SOx" not in src
    assert "- HCl: 잰 굴뚝 1곳, 초과 2칸(굴뚝 1곳, 가장 많은 곳 가나에너지(주) 굴뚝 1 2칸), 근접 0칸, 최고 기준 대비 120%(가나에너지(주) 굴뚝 1)" in src
    assert "[기본 요약] 표에 넣지 않은 물질: HCl 초과 2칸" in src
