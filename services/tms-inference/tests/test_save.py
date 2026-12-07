"""저장 (T015). DB 없이: 가짜 연결이 받은 문장·인자를 본다. 실제 SQL은 migrate 뒤 quickstart §3에서 확인."""
import json

import pytest

import common
import save

RUN = "20261130T1330-abcdef12"
T = "2026-11-30T13:30:00"


class FakeConn:
    def __init__(self, fail_on=None, alerts=None):
        self.calls, self.fail_on, self.alerts = [], fail_on, alerts or []

    def run(self, sql, **kw):
        self.calls.append((sql.strip().split()[0:3], kw))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("db error")
        return self.alerts if "ml.alert_sent" in sql else []


def _decisions(s3, rows):
    return common.put_json(s3, common.RESULTS_BUCKET, common.gold_key("decisions", RUN),
                           {"run_id": RUN, "as_of": T, "rules_version": "v0", "slots": {}, "rows": rows})


def _event(uri, invoke=None):
    return {"run_id": RUN, "decisions_uri": uri, "started_at": "2026-11-30T04:50:00Z",
            "source_changed_at": "2026-11-30T04:40:00Z", "features": {"n_targets": 2, "n_eligible": 1},
            "invoke": invoke or {"slots": {}, "result": "skipped_no_model"},
            "decide": {"stage_counts": {"정상": 1, "판단 보류": 1}}}


ROWS = [
    {"stack_key": "서울|공장|1", "item": "nox", "measured_at": T, "stage": "정상", "rule": "normal",
     "rules_version": "v0", "ratio_pct": 40.0, "entry_prob_60m": None, "pred_ratio_60m": None, "model_ids": {}},
    {"stack_key": "서울|공장|2", "item": "sox", "measured_at": T, "stage": "판단 보류", "rule": "insufficient_history",
     "rules_version": "v0", "ratio_pct": 60.0, "entry_prob_60m": None, "pred_ratio_60m": None, "model_ids": {}},
]


def test_writes_run_then_decisions_in_one_transaction(fake_s3):
    conn = FakeConn()
    out = save.handler(_event(_decisions(fake_s3, ROWS)), s3=fake_s3, conn=conn)
    assert out == {"saved": 2, "n_predictions": 0, "n_changed": 0, "changed": []}
    verbs = [c[0] for c in conn.calls]
    assert verbs[0] == ["BEGIN"] and verbs[-1] == ["COMMIT"]
    assert verbs[1][:3] == ["INSERT", "INTO", "ml.run"] and verbs[2][:3] == ["INSERT", "INTO", "ml.decision"]
    run_kw = conn.calls[1][1]
    assert run_kw["result"] == "skipped_no_model" and run_kw["rules_version"] == "v0"
    assert run_kw["n_targets"] == 2 and run_kw["as_of"] == T
    assert json.loads(run_kw["stage_counts"]) == {"정상": 1, "판단 보류": 1}
    assert json.loads(conn.calls[2][1]["rows"]) == ROWS
    assert conn.calls[3][1] == {"as_of": T, "run_id": RUN}  # 단계 상승 판정 (같은 트랜잭션)


def test_same_run_twice_sends_same_statements(fake_s3):
    uri = _decisions(fake_s3, ROWS)
    a, b = FakeConn(), FakeConn()
    save.handler(_event(uri), s3=fake_s3, conn=a)
    save.handler(_event(uri), s3=fake_s3, conn=b)
    assert a.calls == b.calls  # 같은 키 UPSERT → 행이 늘지 않음 (SC-006)
    assert "ON CONFLICT (measured_at, stack_key, item) DO UPDATE" in save.DECISION_SQL


def test_rollback_on_error(fake_s3):
    conn = FakeConn(fail_on="ml.decision")
    with pytest.raises(RuntimeError):
        save.handler(_event(_decisions(fake_s3, ROWS)), s3=fake_s3, conn=conn)
    assert conn.calls[-1][0] == ["ROLLBACK"]


@pytest.mark.parametrize("invoke, want", [
    ({"result": "skipped_no_model"}, "skipped_no_model"),
    ({"slots": {"nox_clf": {"status": "ok"}}}, "ok"),
    ({"slots": {"nox_clf": {"status": "ok"}, "sox_clf": {"status": "failed"}}}, "partial"),
])
def test_run_result(invoke, want):
    assert save.run_result(invoke) == want


def test_stage_rise_returns_changed_and_readable_message(fake_s3):
    alerts = [["서울|공장|1", "nox", "정상", "주의", "current_caution"],
              ["서울|공장|3", "sox", "경고", "초과", "current_exceed"]]
    rows = ROWS + [{**ROWS[0], "stack_key": "서울|공장|3", "item": "sox", "stage": "초과", "ratio_pct": 104.2}]
    out = save.handler(_event(_decisions(fake_s3, rows)), s3=fake_s3, conn=FakeConn(alerts=alerts))
    assert out["n_changed"] == 2 and out["changed"][1] == {
        "stack_key": "서울|공장|3", "item": "sox", "prev_stage": "경고", "stage": "초과", "rule": "current_exceed"}
    lines = out["message"].split("\n")
    assert lines[0].startswith("기준 시각 2026-11-30 13:30 판정에서 단계가 오른 굴뚝·항목 2개")
    assert lines[2] == "[초과] 서울|공장|3 SOX: 경고 → 초과 (current_exceed, 현재 104.2%)"  # 높은 단계부터
    assert lines[3] == "[주의] 서울|공장|1 NOX: 정상 → 주의 (current_caution, 현재 40.0%)"


def test_many_changes_are_capped_in_payload(fake_s3):
    alerts = [[f"서울|공장|{i}", "nox", "정상", "주의", "current_caution"] for i in range(120)]
    out = save.handler(_event(_decisions(fake_s3, ROWS)), s3=fake_s3, conn=FakeConn(alerts=alerts))
    assert out["n_changed"] == 120 and len(out["changed"]) == save.MAX_LISTED
    assert out["message"].endswith("… 외 70개는 ml.alert_sent에서 확인")


def test_no_message_when_nothing_changed(fake_s3):
    out = save.handler(_event(_decisions(fake_s3, ROWS)), s3=fake_s3, conn=FakeConn())
    assert "message" not in out


def test_predictions_and_explanations_are_saved(fake_s3):
    # E #100 응답 모양 (invoke가 as_of → measured_at을 붙여 저장한 뒤)
    pred = {"stack_key": "서울|공장|1", "item": "nox", "as_of": T + "+09:00", "measured_at": T, "model_id": "N3-C",
            "model_version": None, "entry_prob_60m": 0.42, "entry_pred_60m": 1, "threshold": 0.09, "history_cohort": "complete",
            "shap": {"status": "available", "contribution_unit": "log_odds", "base_value": -1.9, "raw_margin": -0.3,
                     "top3": [{"feature": "ratio_pct", "value": 86.2, "value_unit": "%", "contribution": 0.94},
                              {"feature": "ratio_lag_90m", "value": None, "value_unit": "%", "contribution": float("nan")}]}}
    p_uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("predictions", RUN, "nox_clf.json"),
                            {"model_id": "N3-C", "predictions": [{**pred, "shap": {**pred["shap"], "top3": pred["shap"]["top3"][:1]}}]})
    event = _event(_decisions(fake_s3, ROWS), invoke={"slots": {"nox_clf": {"status": "ok", "uri": p_uri}}, "result": "ok"})
    conn = FakeConn()
    out = save.handler(event, s3=fake_s3, conn=conn)
    assert out["n_predictions"] == 1
    calls = {" ".join(c[0]): c[1] for c in conn.calls}
    got = json.loads(calls["INSERT INTO ml.prediction"]["rows"])
    assert got == [{"stack_key": "서울|공장|1", "item": "nox", "measured_at": T, "slot": "nox_clf", "model_id": "N3-C",
                    "values": {"model_version": None, "entry_prob_60m": 0.42, "entry_pred_60m": 1, "threshold": 0.09},
                    "history_cohort": "complete", "shap_status": "available", "contribution_unit": "log_odds",
                    "base_value": -1.9, "raw_margin": -0.3}]
    assert calls["DELETE FROM ml.explanation"] == {"as_of": T, "slot": "nox_clf"}
    expl = json.loads(calls["INSERT INTO ml.explanation"]["rows"])
    assert expl == [{"stack_key": "서울|공장|1", "item": "nox", "measured_at": T, "slot": "nox_clf", "rank": 1,
                     "feature": "ratio_pct", "contribution": 0.94, "value": 86.2, "value_unit": "%"}]


def test_sox_partial_only_success_is_saved_like_decide(fake_s3):
    # 완전 이력 실패·부분 이력 성공: 판정(④)이 쓴 예측을 저장(⑤)도 넣어야 채점에서 빠지지 않는다 (#124)
    pred = {"stack_key": "서울|공장|1", "item": "sox", "measured_at": T, "entry_prob_60m": 0.4, "entry_pred_60m": 1,
            "threshold": 0.3, "history_cohort": "partial"}
    p_uri = common.put_json(fake_s3, common.RESULTS_BUCKET, common.gold_key("predictions", RUN, "sox_clf.json"),
                            {"model_id": "S5.1-C", "predictions": [pred]})
    slots = {"sox_clf": {"status": "failed", "partial_status": "ok", "uri": p_uri},
             "nox_clf": {"status": "failed", "uri": p_uri}}
    out = save.handler(_event(_decisions(fake_s3, ROWS), invoke={"slots": slots, "result": "partial"}),
                       s3=fake_s3, conn=FakeConn())
    assert out["n_predictions"] == 1


def test_prediction_rows_nan_becomes_null_and_unsupported_shap():
    preds, expl = save.prediction_rows({"nox_reg": {"model_id": "m", "predictions": [
        {"stack_key": "a", "item": "nox", "measured_at": T, "model_id": "RN1", "pred_ratio_60m": 80.0,
         "shap": {"status": "unsupported_model", "top3": [], "reason": "RF"}}]}})
    assert preds[0]["shap_status"] == "unsupported_model" and expl["nox_reg"] == []
    assert preds[0]["values"] == {"pred_ratio_60m": 80.0} and preds[0]["model_id"] == "RN1"
    _, expl = save.prediction_rows({"nox_clf": {"model_id": "m", "predictions": [
        {"stack_key": "a", "item": "nox", "measured_at": T, "explanation": [{"feature": "x", "contribution": float("nan")}]}]}})
    assert expl["nox_clf"][0]["contribution"] is None


def test_failed_or_skipped_slot_results():
    assert save.run_result({"slots": {"nox_clf": {"status": "ok"}, "sox_clf": {"status": "skipped"}}}) == "ok"
    assert save.run_result({"slots": {"nox_clf": {"status": "failed"}}, "result": "failed"}) == "partial"
