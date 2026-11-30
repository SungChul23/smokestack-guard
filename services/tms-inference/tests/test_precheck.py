import pytest

import common
import precheck


def _put(s3, collector=None, state=None):
    if collector:
        common.put_json(s3, common.RAW_BUCKET, common.COLLECTOR_STATE_KEY, collector)
    if state:
        common.put_json(s3, common.RESULTS_BUCKET, common.INFERENCE_STATE_KEY, state)


def test_newer_collector_state_runs(fake_s3):
    _put(fake_s3, {"last_changed_at": "2026-11-30T05:10:00Z"}, {"source_changed_at": "2026-11-30T04:40:00Z"})
    out = precheck.handler({}, s3=fake_s3)
    assert out == {"has_new": True, "source_changed_at": "2026-11-30T05:10:00Z", "force": False}


def test_same_or_older_skips(fake_s3):
    _put(fake_s3, {"last_changed_at": "2026-11-30T05:10:00Z"}, {"source_changed_at": "2026-11-30T05:10:00+00:00"})
    assert precheck.handler({}, s3=fake_s3)["has_new"] is False


def test_first_run_without_state_runs(fake_s3):
    _put(fake_s3, {"last_changed_at": "2026-11-30T05:10:00Z"})
    assert precheck.handler(None, s3=fake_s3)["has_new"] is True


def test_force_runs_even_when_processed(fake_s3):
    _put(fake_s3, {"last_changed_at": "2026-11-30T05:10:00Z"}, {"source_changed_at": "2026-11-30T05:10:00Z"})
    assert precheck.handler({"force": True}, s3=fake_s3)["has_new"] is True


def test_missing_collector_state_fails(fake_s3):
    with pytest.raises(RuntimeError, match="수집기 상태"):
        precheck.handler({}, s3=fake_s3)


def test_state_written_by_state_machine_is_double_encoded(fake_s3):
    # 상태 머신 Commit(aws-sdk:s3:putObject + States.JsonToString)이 실제로 쓴 모양 (2026-11-30 첫 실행)
    import json

    _put(fake_s3, {"last_changed_at": "2026-11-30T08:10:00+00:00"})
    inner = json.dumps({"run_id": "20261130T1600-5d392bba", "source_changed_at": "2026-11-30T08:10:00+00:00"})
    fake_s3.put_object(Bucket=common.RESULTS_BUCKET, Key=common.INFERENCE_STATE_KEY, Body=json.dumps(inner))
    assert precheck.handler({}, s3=fake_s3)["has_new"] is False
    assert precheck.handler({"force": True}, s3=fake_s3)["has_new"] is True
