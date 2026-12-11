"""spec 324: AI 판정 결과(ml.decision·ml.explanation·ml.run, 마이그레이션 009)를 읽는 도구.

시험 DB에 운영과 같은 모양으로 가짜 판정을 넣는다(실행 → 예측 → 설명 → 판정, 외래 키 순서 그대로).
모델이 바뀌어도(확률·예측·설명 없음) 깨지지 않는지, 실측과 모델 추정을 나눠 보이는지 본다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.tools.plan_call import Ctx, run_tool
from app.tools.render import render
from tests.conftest import AS_OF, NOW, stack_key

T = AS_OF - timedelta(minutes=30)  # 판정 기준 시각(최신 측정 11:30보다 30분 앞: 늦어짐 아님)
OLD = AS_OF - timedelta(hours=3)


@pytest.fixture(autouse=True)
def _clean_ml(request):
    """시험 DB는 세션 하나를 같이 쓴다: 시험마다 ml 행을 비운다(다른 시험 파일은 ml을 쓰지 않는다)."""
    yield
    if "pgdb" in request.fixturenames:
        c = request.getfixturevalue("pgdb").conn
        for table in ("ml.explanation", "ml.prediction", "ml.decision", "ml.alert_sent", "ml.run"):  # TRUNCATE는 다른 연결의 잠금을 기다릴 수 있어 DELETE
            c.execute(f"DELETE FROM {table}")


def _seed(db, *, at: datetime = T, rows: list[tuple] | None = None, explain: bool = True) -> None:
    """rows: (사업장, 굴뚝, 물질, 단계, 규칙, 비율, 확률, 예측)"""
    c = db.conn
    run_id = f"run-{at:%H%M}"
    c.execute(
        "INSERT INTO ml.run (run_id, as_of, started_at, finished_at, rules_version, result, stage_counts) VALUES (%s,%s,now(),now(),'v1','ok','{}') ON CONFLICT DO NOTHING",
        (run_id, at),
    )
    rows = rows if rows is not None else [
        ("S1", "1", "nox", "경고", "current_warn", 83.1, 0.64, None),
        ("S1", "1", "sox", "정상", "normal", 12.0, 0.01, None),
        ("S1", "2", "nox", "판단 보류", "status_not_ok", None, None, None),
        ("S2", "1", "nox", "주의", "current_caution", 72.0, 0.81, None),
        ("S3", "1", "nox", "정상", "normal", 30.0, 0.55, None),
        ("S4", "1", "nox", "초과", "current_exceed", 104.0, None, None),
    ]
    for sid, code, item, stage, rule, ratio, prob, pred in rows:
        key = stack_key(sid, code)
        slot = f"{item}_clf"
        if prob is not None:
            c.execute("INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, values, written_at) VALUES (%s,%s,%s,%s,%s,'N5.1-C','{}',now())",
                      (at, key, item, slot, run_id))
            if explain:
                for rank, (feat, contrib, val) in enumerate([("ratio_rolling_max_3h", 0.31, 95.0), ("ratio_slope_3h", 0.12, 4.2), ("mystery_feature", -0.05, 1.0)], start=1):
                    c.execute("INSERT INTO ml.explanation (measured_at, stack_key, item, slot, rank, feature, contribution, value) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                              (at, key, item, slot, rank, feat, contrib, val))
        c.execute(
            """INSERT INTO ml.decision (measured_at, stack_key, item, stage, rule, rules_version, ratio_pct, entry_prob_60m, pred_ratio_60m, model_ids, run_id, written_at)
               VALUES (%s,%s,%s,%s,%s,'v1',%s,%s,%s,%s,%s,now())""",
            (at, key, item, stage, rule, ratio, prob, pred, json.dumps({slot: "N5.1-C"} if prob is not None else {}), run_id),
        )


def call(db, tool, args, favorites=None):
    return run_tool(tool, args, Ctx(db, NOW, favorites or []))


# ── 판정 상태 ────────────────────────────────────────────────
def test_stack_status_separates_measured_and_model(pgdb):
    _seed(pgdb)
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1"})
    assert r.status == "ok" and [x["item"] for x in r.rows] == ["NOx", "SOx"]  # 단계 높은 순
    nox = r.rows[0]
    assert nox["stage"] == "경고" and nox["rule"] == "지금 비율이 기준의 80% 이상" and nox["ratio_pct"] == 83.1 and nox["prob_pct"] == 64
    assert "pred_pct" not in nox and all(c["key"] != "pred_pct" for c in r.columns)  # 예측 비율이 전부 비면 칸을 숨긴다
    text = render(r)
    assert "판정 때 비율 83%(실측) · 60분 안 진입 점수 64%(모델 참고) · 최신 실측 11:30 40%" in text  # 12-08 E 01: 판정 뒤 실측이 있으면 '지금'이라 하지 않는다
    assert "규칙 v1 · 모델 N5.1-C" in text and "판정도 아닙니다" in text and r.meta.as_of == T


def test_site_lists_its_stacks_with_hold_reason_and_no_zero_fill(pgdb):
    _seed(pgdb)
    r = call(pgdb, "decision_status", {"scope": "site_named", "name": "가나에너지"})
    hold = next(x for x in r.rows if x["stage"] == "판단 보류")
    assert hold["rule"].startswith("측정 상태 이상") and hold["ratio_pct"] is None and hold["prob_pct"] is None
    assert r.rows[-1]["stage"] == "판단 보류"  # 판단 보류는 맨 뒤
    assert "진입 점수 예측 없음(" in render(r)


def test_cause_shows_top3_as_candidates_and_keeps_unknown_feature_names(pgdb):
    _seed(pgdb)
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox", "view": "cause"})
    assert [x["basis"] for x in r.rows] == ["최근 3시간 최고 비율 95%(진입 점수를 높임)", "최근 3시간 비율 기울기 4.2%p/30분(진입 점수를 높임)", "mystery_feature 1(진입 점수를 낮춤)"]
    text = render(r)
    assert "원인 확정이 아니라 모델이 본 근거 후보" in text and "판정 경고(실측 80% 이상): 지금 비율이 기준의 80% 이상(규칙)" in text


def test_cause_without_explanation_falls_back_to_rule(pgdb):
    _seed(pgdb, explain=False)
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox", "view": "cause"})
    assert r.status == "ok" and r.summary["has_explanation"] is False and "규칙 판정 이유만" in render(r)


def test_no_decisions_yet_is_empty_with_reason(pgdb):
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1"})
    assert r.status == "empty" and "추론 실행 기록 없음" in render(r)


def test_stale_decision_is_announced(pgdb):
    _seed(pgdb, at=OLD, rows=[("S1", "1", "nox", "주의", "current_caution", 71.0, 0.4, None)])
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox"})
    assert r.summary["stale"] and "180분 늦습니다" in render(r)


def test_other_pollutants_have_no_decision(pgdb):
    _seed(pgdb)
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "pollutant": "dust"})
    assert r.status == "empty" and "NOx, SOx만" in render(r)


def test_national_scope_needs_a_target(pgdb):
    _seed(pgdb)
    assert call(pgdb, "decision_status", {"scope": "national"}).status == "error"


# ── 곧 넘을 곳 ───────────────────────────────────────────────
def test_forecast_orders_by_stage_then_probability_and_counts(pgdb):
    _seed(pgdb)
    r = call(pgdb, "forecast", {"scope": "national", "pollutant": "nox"})
    assert [x["stage"] for x in r.rows] == ["초과", "경고", "주의", "정상"]  # 판단 보류는 뺀다, 정상은 확률이 있을 때만
    assert r.rows[0]["prob_pct"] is None and r.rows[3]["prob_pct"] == 55
    assert {k: v for k, v in r.summary.items() if k != "n_already_risk"} == {"n": 5, "n_alert": 3, "n_prob": 3, "n_ai_warn": 0, "threshold_pct": 50, "top_n": 10}
    assert "주의 이상 3곳(실측), 60분 안 진입 확률 50% 이상 3곳(모델 추정, 참고)" in render(r)


def test_forecast_region_and_top_n(pgdb):
    _seed(pgdb)
    r = call(pgdb, "forecast", {"scope": "region", "region": "경기", "pollutant": "nox", "top_n": 1})
    assert [x["stack"] for x in r.rows] == ["사아정유 굴뚝 1"] and r.summary["n"] == 3


def test_forecast_uses_only_the_latest_time(pgdb):
    _seed(pgdb, at=OLD, rows=[("S2", "1", "nox", "위험", "current_danger", 92.0, 0.9, None)])
    _seed(pgdb, rows=[("S2", "1", "nox", "정상", "normal", 20.0, 0.1, None)])
    r = call(pgdb, "forecast", {"scope": "national", "pollutant": "nox"})
    assert [x["stage"] for x in r.rows] == ["정상"] and r.meta.as_of == T


def test_forecast_empty_when_nothing(pgdb):
    r = call(pgdb, "forecast", {"scope": "national", "pollutant": "sox"})
    assert r.status == "empty" and "추론 실행 기록 없음" in render(r)


@pytest.mark.parametrize("prob,pred", [(None, None), (0.3, None), (None, 88.0), (0.7, 95.5)])
def test_any_empty_combination_does_not_break(pgdb, prob, pred):
    _seed(pgdb, rows=[("S1", "1", "nox", "주의", "current_caution", 75.0, prob, pred)], explain=prob is not None)
    for view in ("status", "cause"):
        r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox", "view": view})
        assert r.status == "ok" and render(r)
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox"})
    assert ("pred_pct" in r.rows[0]) == (pred is not None)


# ── 꼬리물기(카드) ──────────────────────────────────────────
def _next(db, card, args):
    from app.tools.card_runner import follow_up, run_card

    ctx = Ctx(db, NOW, [])
    res, prep = run_card({"card": card, "args": args}, ctx=lambda: ctx)
    return res, follow_up(res, prep, frozenset(), db)


def test_decision_card_leads_to_cause_then_trend(pgdb):
    _seed(pgdb)
    res, nxt = _next(pgdb, "decision", {"scope": "stack_selected", "target": "S1:1", "pollutant": "nox"})
    assert res.status == "ok" and nxt["plan"]["card"] == "alert_cause" and nxt["plan"]["args"]["target"] == "S1:1"
    assert nxt["title"] == "가나에너지(주) 굴뚝 1 경고 원인"
    res2, nxt2 = _next(pgdb, "alert_cause", nxt["plan"]["args"])
    assert res2.summary["view"] == "cause" and nxt2["plan"]["card"] == "trend"


def test_normal_decision_leads_to_trend(pgdb):
    _seed(pgdb)
    _, nxt = _next(pgdb, "decision", {"scope": "stack_selected", "target": "S1:1", "pollutant": "sox"})
    assert nxt["plan"]["card"] == "trend"


def test_forecast_card_leads_to_cause_of_the_first(pgdb):
    _seed(pgdb)
    res, nxt = _next(pgdb, "forecast", {"scope": "national", "pollutant": "nox"})
    assert res.rows[0]["stack"] == "사아정유 굴뚝 1" and nxt["plan"]["card"] == "alert_cause" and nxt["plan"]["args"]["target"] == "S4:1"


# ── 자유 입력(모델 도구, 2026-12-04 연결) ───────────────────────
def test_free_input_decision_cause_answers_from_the_table_with_one_model_call(pgdb):
    from app.chat import AskInput, ask
    from tests.test_chat import FakeBedrock, use

    _seed(pgdb)
    bd = FakeBedrock(use(("decision_status", {"scope": "stack_named", "name": "가나에너지 1번 굴뚝", "pollutant": "nox", "view": "cause"})))
    out = ask(AskInput(message="가나에너지 1번 굴뚝 왜 경고야?", sub="test-sub"), db=pgdb, bedrock=bd, now=NOW, favorites=[], guardrail=None)
    assert "최근 3시간 최고 비율 95%" in out["text"] and "근거 후보" in out["text"] and "판정 기준(" in out["text"]
    assert len(bd.calls) == 1  # 결과가 정상이면 모델을 다시 부르지 않는다


def test_free_input_forecast_then_cause_of_the_first(pgdb):
    from app.chat import AskInput, ask
    from tests.test_chat import FakeBedrock, use

    _seed(pgdb)
    bd = FakeBedrock(use(("forecast", {"scope": "national", "then": {"tool": "decision_status", "pick": 1}})))
    out = ask(AskInput(message="곧 넘을 곳 1위 판정 상태", sub="test-sub"), db=pgdb, bedrock=bd, now=NOW, favorites=[], guardrail=None)
    assert [r["tool"] for r in out["results"]] == ["forecast", "decision_status"]
    assert out["results"][1]["rows"][0]["stack"] == "사아정유 굴뚝 1"
    assert out["results"][1]["summary"]["view"] == "status"


def test_free_input_forecast_then_cause_view(pgdb):
    from app.chat import AskInput, ask
    from tests.test_chat import FakeBedrock, use

    _seed(pgdb)
    bd = FakeBedrock(use(("forecast", {"scope": "national", "then": {"tool": "decision_status", "pick": 2, "view": "cause"}})))
    out = ask(AskInput(message="곧 넘을 곳 2위 왜 경고야", sub="test-sub"), db=pgdb, bedrock=bd, now=NOW, favorites=[], guardrail=None)
    second = out["results"][1]
    assert second["summary"]["view"] == "cause" and second["rows"][0]["stack"] == "가나에너지(주) 굴뚝 1" and "근거 후보" in out["text"]


def test_a_form_for_the_decision_tool_opens_the_screen_card(pgdb):
    """모델은 도구 이름(decision_status)으로 폼을 연다. 화면 카드 id로 바꿔 보낸다: 근거면 alert_cause, 아니면 decision(spec 325 시험에서 발견)."""
    from app.chat import AskInput, ask
    from tests.test_chat import FakeBedrock, use

    for known, card in (({"view": "cause"}, "alert_cause"), ({}, "decision")):
        bd = FakeBedrock(use(("request_form", {"card": "decision_status", "missing": ["name"], "known": known})))
        out = ask(AskInput(message="이 굴뚝 왜 경고야?", sub="t"), db=pgdb, bedrock=bd, now=NOW, favorites=[], guardrail=None)
        assert out["status"] == "form" and out["form"]["card"] == card
    from app.tools import catalog as C

    assert C.prepare({"card": "decision_status", "args": {"scope": "stack_selected", "target": "S1:1"}}).card == "decision"  # 별칭


def test_then_can_switch_the_pollutant(pgdb):
    """'1위 굴뚝 SOx 추이': 이어 보기에서 물질을 바꿀 수 있다(사용자 흉내 시나리오에서 발견, 2026-12-04)."""
    from app.chat import AskInput, ask
    from tests.test_chat import FakeBedrock, use

    bd = FakeBedrock(use(("rank", {"scope": "national", "period": "yesterday", "then": {"tool": "trend", "pick": 1, "pollutant": "sox"}})))
    out = ask(AskInput(message="어제 1위 굴뚝 SOx 추이", sub="t"), db=pgdb, bedrock=bd, now=NOW, favorites=[], guardrail=None)
    assert [r["tool"] for r in out["results"]][0] == "rank_stacks" and "SOx" in out["results"][1]["title"]
    assert len([c for c in bd.calls if "toolConfig" in c]) == 1  # 도구 고르기는 1회(나머지는 연결 요약)


def test_why_alert_shows_only_alert_items(pgdb):
    _seed(pgdb)
    r = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S1:1", "view": "cause"})
    assert {x["item"] for x in r.rows} == {"NOx"}  # SOx는 정상이라 '왜 경고야'에 넣지 않는다


# ── 판정 규칙 v2(E #123, 운영 2026-12-07 18:32~): observation_invalid·model_entry ─────────────
def test_v2_rules_have_korean_reasons_and_old_names_stay():
    from app.tools.ml_labels import rule_ko, stage_label

    assert rule_ko("observation_invalid") == "측정 상태 이상 또는 값 없음(점검·교정·미수신 등)"
    assert rule_ko("model_entry") == "AI가 60분 안에 기준 90% 진입을 예측함"
    assert rule_ko("status_not_ok").startswith("측정 상태 이상") and rule_ko("insufficient_history") == "판정에 필요한 이력이 부족함"  # 18:30 전 행
    assert (stage_label("경고", "model_entry"), stage_label("경고", "current_warn"), stage_label("위험", "current_danger")) == ("AI 사전 예측", "경고(실측 80% 이상)", "위험")


V2_ROWS = [
    ("S1", "1", "nox", "경고", "model_entry", 62.0, 0.71, None),  # 지금 62%인데 AI가 경고로 올림
    ("S1", "2", "nox", "경고", "current_warn", 84.0, 0.30, None),  # 실측 80% 이상
    ("S2", "1", "nox", "판단 보류", "observation_invalid", None, None, None),
    ("S3", "1", "nox", "경고", "model_entry", 85.0, 0.66, None),  # 지금 80~90%도 AI 규칙이 먼저라 model_entry
]


def test_two_kinds_of_warning_are_told_apart_with_the_current_percent(pgdb):
    _seed(pgdb, rows=V2_ROWS)
    r = call(pgdb, "decision_status", {"scope": "site_named", "name": "가나에너지"})
    by = {x["stack"]: x for x in r.rows}
    assert by["가나에너지(주) 굴뚝 1"]["stage_label"] == "AI 사전 예측" and by["가나에너지(주) 굴뚝 2"]["stage_label"] == "경고(실측 80% 이상)"
    text = render(r)
    assert "가나에너지(주) 굴뚝 1 · NOx: AI 사전 예측 — 판정 때 62%(실측)이지만 모델이 60분 안 기준 90% 진입을 예측했습니다(진입 점수 71%, 모델 참고) · 최신 실측 11:30" in text
    assert "가나에너지(주) 굴뚝 2 · NOx: 경고(실측 80% 이상) — 지금 비율이 기준의 80% 이상. 판정 때 비율 84%(실측)" in text


def test_forecast_counts_ai_warnings_and_hold_reason_is_v2(pgdb):
    _seed(pgdb, rows=V2_ROWS)
    r = call(pgdb, "forecast", {"scope": "national", "pollutant": "nox"})
    # 주의 이상은 실측만: 84%(실측 경고)와 85%(AI 판정이지만 실측 등급 경고) = 2곳. 62% AI 판정은 실측 주의 미만이라 빠지고 AI 사전 예측으로만 센다
    assert r.summary["n_alert"] == 2 and r.summary["n_ai_warn"] == 2
    assert "NOx 주의 이상 2곳(실측), AI 사전 예측 2곳(모델이 60분 안 기준 90% 진입 예측)" in render(r)
    assert {x["stage_label"] for x in r.rows} == {"AI 사전 예측", "경고(실측 80% 이상)"}
    hold = call(pgdb, "decision_status", {"scope": "stack_selected", "target": "S2:1"})
    assert hold.rows[0]["rule"] == "측정 상태 이상 또는 값 없음(점검·교정·미수신 등)"



# ── 12-08 E 요청(보완 요청서) 01·03·06: 판정 결과에 그 굴뚝·물질의 최신 실측과 코드가 정한 표시를 칸으로 ──────────
def test_decision_rows_carry_the_latest_measurement_and_say_previous_prediction(pgdb):
    """판정 11:00, 최신 실측 11:30 → 한 칸 차이여도 '이전 예측'(E 01). 실측 시각·상태·비율은 굴뚝·물질마다 따로."""
    _seed(pgdb)
    r = call(pgdb, "decision_status", {"scope": "stack_named", "name": "가나에너지(주) 1번"})
    nox = next(x for x in r.rows if x["item"] == "NOx")
    assert nox["decided_at"] == T and nox["target_at"] == T + timedelta(minutes=60)
    assert nox["obs_at"] == AS_OF and nox["freshness"] == "이전 예측(판정 뒤 실측 1칸이 더 있음)"
    assert nox["score"] == "64%" and r.summary["n_previous"] >= 1
    labels = [c["label"] for c in r.columns]
    assert "판정 시점" in labels and "최신 실측 기준 대비" in labels and any("확률로 단정 못 함" in x for x in labels)


def test_score_text_says_below_one_percent_and_no_prediction_with_a_reason():
    from app.tools.queries_ml import score_text

    assert score_text("정상", 0.0017) == "1% 미만" and score_text("정상", 0.0) == "0%" and score_text("정상", 0.64) == "64%"
    assert score_text("판단 보류", None) == "예측 없음(판단 보류: 측정 상태 이상)" and score_text("정상", None).startswith("예측 없음(")


def test_ai_facts_do_not_use_an_old_normal_value_as_now_and_skip_entry_for_current_risk():
    from app.tools.queries_ml import ai_facts

    at = datetime(2026, 12, 8, 13, 0)
    down = {"measured_at": at + timedelta(minutes=30), "ratio_pct": None, "status_code": 4, "display_ko": "점검", "ok_at": at, "ok_ratio": 88.0}
    f = ai_facts({"measured_at": at, "stage": "경고", "entry_prob_60m": 0.7}, down, at + timedelta(minutes=40))
    assert f["obs_state"] == "점검" and f["obs_ratio_pct"] is None and f["last_ok_ratio_pct"] == 88.0  # 직전 정상값은 지난 값으로만
    risk = {"measured_at": at, "ratio_pct": 95.0, "status_code": 0, "display_ko": "정상"}
    g = ai_facts({"measured_at": at, "stage": "위험", "entry_prob_60m": 0.9}, risk, at)
    assert g["obs_grade"] == "위험" and g["entry_target"].startswith("해당 없음") and g["freshness"].startswith("최신 판정")
    late = ai_facts({"measured_at": at, "stage": "정상", "entry_prob_60m": 0.1}, risk, at + timedelta(hours=3))
    assert late["lag"] == "실측이 3시간 늦음"



def test_cause_keeps_score_reasons_to_the_classification_slot_and_shows_regression_apart(pgdb):
    """12-08 E 요청 05(T08): 분류 근거가 3개보다 적어도 회귀 근거를 끼워 넣지 않는다. 회귀 근거는 따로, 기여는 %p."""
    _seed(pgdb, rows=[("S1", "1", "nox", "경고", "current_warn", 83.1, 0.64, 88.0)], explain=False)
    key = stack_key("S1", "1")
    c = pgdb.conn
    c.execute("INSERT INTO ml.prediction (measured_at, stack_key, item, slot, run_id, model_id, values, written_at) VALUES (%s,%s,'nox','nox_reg','run-1100','N5.1-R','{}',now())", (T, key))
    c.execute("INSERT INTO ml.explanation (measured_at, stack_key, item, slot, rank, feature, contribution, value) VALUES (%s,%s,'nox','nox_clf',1,'headroom_pct',0.2,7.0)", (T, key))
    c.execute("INSERT INTO ml.explanation (measured_at, stack_key, item, slot, rank, feature, contribution, value) VALUES (%s,%s,'nox','nox_reg',1,'ratio_lag_30m',2.34,81.0)", (T, key))
    r = call(pgdb, "decision_status", {"scope": "stack_named", "name": "가나에너지(주) 1번", "view": "cause"})
    clf = [x["basis"] for x in r.rows if x["kind"] == "진입 점수 근거"]
    reg = [x["basis"] for x in r.rows if x["kind"] == "60분 뒤 예측 비율 근거"]
    assert clf == ["90% 위험선까지 여유 7%p(진입 점수를 높임)"]  # 하나뿐이어도 회귀 근거를 섞지 않는다
    assert reg == ["30분 전 비율 81%(예측 비율 +2.3%p)"]
    text = render(r)
    assert "진입 점수 근거 후보: ① 90% 위험선까지 여유 7%p" in text and "60분 뒤 예측 비율 근거 후보: ① 30분 전 비율 81%(예측 비율 +2.3%p)" in text


# ── 자유 입력의 예측 목록(12-10): 위험 진입을 예측한 굴뚝만 ──
def test_entry_list_has_only_predicted_stacks_in_score_order(pgdb):
    _seed(pgdb, rows=[*V2_ROWS, ("S4", "1", "nox", "초과", "current_exceed", 104.0, None, None), ("S1", "1", "sox", "경고", "model_entry", 70.0, 0.40, None)])
    r = call(pgdb, "forecast", {"scope": "national", "entry": True})
    assert [(x["stack"], x["item"], x["prob_pct"]) for x in r.rows] == [("가나에너지(주) 굴뚝 1", "NOx", 71), (r.rows[1]["stack"], "NOx", 66)]  # 이미 초과한 곳·실측 경고는 없다
    assert r.rows[0]["also"] == "SOx" and r.summary["n_ai_warn"] == 2 and "굴뚝은 2곳입니다" in render(r)
    top = call(pgdb, "forecast", {"scope": "national", "entry": True, "top_n": 1})
    assert len(top.rows) == 1 and top.summary["n_ai_warn"] == 2
    assert [x["item"] for x in call(pgdb, "forecast", {"scope": "national", "entry": True, "pollutant": "sox"}).rows] == ["SOx"]


def test_entry_list_leaves_out_stacks_that_are_already_in_danger(pgdb):
    """판정 뒤 들어온 실측이 92%: '곧'이 아니라 이미 위험이다. 빼되 이름과 값은 알린다."""
    _seed(pgdb, rows=[("S1", "2", "nox", "경고", "model_entry", 85.0, 0.8, None)])
    r = call(pgdb, "forecast", {"scope": "national", "entry": True})
    assert r.status == "empty" and r.summary["n_passed"] == 1 and "가나에너지(주) 굴뚝 2 NOx 92.0%" in render(r)


def test_entry_list_empty_says_why(pgdb):
    assert "추론 실행 기록 없음" in render(call(pgdb, "forecast", {"scope": "national", "entry": True}))
    _seed(pgdb, rows=[("S2", "1", "nox", "판단 보류", "observation_invalid", None, None, None)])
    text = render(call(pgdb, "forecast", {"scope": "national", "entry": True}))
    assert "위험 진입을 예측한 굴뚝이 없습니다" in text and "판단 보류" in text
