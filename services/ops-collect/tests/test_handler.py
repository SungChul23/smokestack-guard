from datetime import UTC, date, datetime

import pytest
from conftest import ENV

import handler


def test_target_days_default_is_kst_yesterday():
    # 2026-12-02 00:30 UTC = 09:30 KST → 어제는 12-01
    assert handler.target_days({}, datetime(2026, 12, 2, 0, 30, tzinfo=UTC)) == [date(2026, 12, 1)]
    # 2026-12-01 16:00 UTC = 12-02 01:00 KST → 어제는 12-01
    assert handler.target_days({}, datetime(2026, 12, 1, 16, 0, tzinfo=UTC)) == [date(2026, 12, 1)]


def test_target_days_range_and_limits():
    assert handler.target_days({"date": "2026-11-30"}) == [date(2026, 11, 30)]
    assert handler.target_days({"from": "2026-11-29", "to": "2026-12-01"}) == [
        date(2026, 11, 29), date(2026, 11, 30), date(2026, 12, 1)]
    with pytest.raises(ValueError):
        handler.target_days({"from": "2026-12-01", "to": "2026-11-29"})
    with pytest.raises(ValueError):
        handler.target_days({"from": "2026-01-01", "to": "2026-12-01"})


def test_jsonl_one_object_per_line_and_empty():
    assert handler.to_jsonl([]) == b""
    body = handler.to_jsonl([{"a": 1, "b": "가"}, {"a": 2}]).decode()
    assert body == '{"a":1,"b":"가"}\n{"a":2}\n'


def test_one_kind_failing_does_not_stop_others(fake_s3, monkeypatch):
    monkeypatch.setattr(handler.summarize, "collect_daily", lambda *a: [{"x": 1}])
    monkeypatch.setattr(handler.summarize, "pipeline_runs", lambda *a: [])
    monkeypatch.setattr(handler.summarize, "agent_daily", lambda *a: (_ for _ in ()).throw(RuntimeError("logs")))
    monkeypatch.setattr(handler.summarize, "cost_daily", lambda *a: [{"y": 2}])
    monkeypatch.setattr(handler.summarize, "sfn_runs", lambda *a: [])
    monkeypatch.setattr(handler.smoke_live, "collect", lambda *a: (_ for _ in ()).throw(RuntimeError("ivs")))
    out = handler.run({"date": "2026-12-01"}, {"s3": fake_s3, "logs": None, "ce": None, "sfn": None}, ENV)
    keys = sorted(p["Key"] for p in fake_s3.puts)
    assert keys == ["ops/collect_daily/dt=2026-12-01/part.jsonl", "ops/cost_daily/dt=2026-12-01/part.jsonl",
                    "ops/pipeline_run/dt=2026-12-01/part.jsonl", "ops/sfn_run/dt=2026-12-01/part.jsonl"]
    assert out["failures"][0] == {"day": "2026-12-01", "kind": "agent_daily", "error": "RuntimeError: logs"}
    assert [f["kind"] for f in out["failures"][1:]] == ["smoke_live_daily", "smoke_event", "smoke_viewers_5m"]
    assert out["days"][0]["collect_daily"]["rows"] == 1 and out["days"][0]["pipeline_run"]["rows"] == 0


def test_rerun_same_day_overwrites_same_key(fake_s3, monkeypatch):
    for k in ("collect_daily", "pipeline_runs", "agent_daily", "cost_daily", "sfn_runs"):
        monkeypatch.setattr(handler.summarize, k, lambda *a: [{"v": 1}])
    monkeypatch.setattr(handler.smoke_live, "collect", lambda *a: {k: [{"v": 1}] for k in handler.SMOKE_KINDS})
    clients = {"s3": fake_s3, "logs": None, "ce": None, "sfn": None}
    handler.run({"date": "2026-12-01"}, clients, ENV)
    handler.run({"date": "2026-12-01"}, clients, ENV)
    assert len(fake_s3.objects["ops"]) == 8  # 같은 키를 덮어써 종류당 1개뿐


def test_smoke_tables_read_sources_once_per_day(fake_s3, monkeypatch):
    for k in ("collect_daily", "pipeline_runs", "agent_daily", "cost_daily", "sfn_runs"):
        monkeypatch.setattr(handler.summarize, k, lambda *a: [])
    calls = []
    monkeypatch.setattr(handler.smoke_live, "collect",
                        lambda *a: calls.append(a[-1]) or {"smoke_live_daily": [{"d": 1}], "smoke_event": [],
                                                           "smoke_viewers_5m": [{"v": 1}, {"v": 2}]})
    out = handler.run({"from": "2026-12-08", "to": "2026-12-09"}, {"s3": fake_s3}, ENV)
    assert calls == [date(2026, 12, 8), date(2026, 12, 9)]
    assert out["days"][1]["smoke_viewers_5m"]["rows"] == 2 and out["days"][1]["smoke_event"]["rows"] == 0
