"""저장 (T015). DB 없이: 가짜 연결이 받은 문장·인자를 본다. 실제 SQL은 migrate 뒤 quickstart §3에서 확인."""
import json

import pytest

import common
import save

RUN = "20261130T1330-abcdef12"
T = "2026-11-30T13:30:00"


class FakeConn:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def run(self, sql, **kw):
        self.calls.append((sql.strip().split()[0:3], kw))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("db error")
        return []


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
    assert out == {"saved": 2, "changed": []}
    verbs = [c[0] for c in conn.calls]
    assert verbs[0] == ["BEGIN"] and verbs[-1] == ["COMMIT"]
    assert verbs[1][:3] == ["INSERT", "INTO", "ml.run"] and verbs[2][:3] == ["INSERT", "INTO", "ml.decision"]
    run_kw = conn.calls[1][1]
    assert run_kw["result"] == "skipped_no_model" and run_kw["rules_version"] == "v0"
    assert run_kw["n_targets"] == 2 and run_kw["as_of"] == T
    assert json.loads(run_kw["stage_counts"]) == {"정상": 1, "판단 보류": 1}
    assert json.loads(conn.calls[2][1]["rows"]) == ROWS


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
