from datetime import date, datetime, timedelta, timezone

import pytest

import summarize


class FakeLogs:
    def __init__(self, results_by_query, statuses=("Running", "Complete")):
        self.results_by_query = results_by_query
        self.statuses = list(statuses)
        self.started = []
        self.stopped = []

    def start_query(self, logGroupName, startTime, endTime, queryString, limit):
        self.started.append({"group": logGroupName, "start": startTime, "end": endTime, "query": queryString})
        return {"queryId": f"q{len(self.started)}"}

    def get_query_results(self, queryId):
        idx = int(queryId[1:]) - 1
        status = self.statuses[0] if len(self.statuses) == 1 else self.statuses.pop(0)
        if status != "Complete":
            return {"status": status}
        self.statuses = ["Complete"]
        q = self.started[idx]["query"]
        rows = self.results_by_query["time" if "pct(" in q else "status"]
        return {"status": "Complete", "results": [[{"field": k, "value": v} for k, v in r.items()] for r in rows]}

    def stop_query(self, queryId):
        self.stopped.append(queryId)


TIME = [{"event": "agent_ask", "n": "12", "ms_avg": "3200.5", "ms_p95": "8100"},
        {"event": "agent_guard", "n": "4", "ms_avg": "250", "ms_p95": "400"}]
STATUS = [{"event": "agent_ask", "status": "ok", "n": "9"},
          {"event": "agent_ask", "status": "blocked", "n": "2"},
          {"event": "agent_ask", "status": "error", "n": "1"},
          {"event": "agent_guard", "action": "BLOCKED", "n": "3"},
          {"event": "agent_guard", "action": "DETECTED", "n": "1"}]


def test_daily_counts_and_latency():
    logs = FakeLogs({"time": TIME, "status": STATUS})
    rows = summarize.agent_daily(logs, "/tms/app/agent", date(2026, 12, 1), sleep=lambda s: None)
    assert rows == [
        {"activity_date": "2026-12-01", "event": "agent_ask", "n": 12, "n_blocked": 2, "n_error": 1,
         "latency_ms_avg": 3200.5, "latency_ms_p95": 8100.0},
        {"activity_date": "2026-12-01", "event": "agent_guard", "n": 4, "n_blocked": 3, "n_error": 0,
         "latency_ms_avg": 250.0, "latency_ms_p95": 400.0},
    ]
    q = logs.started[0]
    assert q["group"] == "/tms/app/agent"
    kst_midnight = int(datetime(2026, 12, 1, tzinfo=timezone(timedelta(hours=9))).timestamp())
    assert q["start"] == kst_midnight and q["end"] - q["start"] == 86399  # 2026-12-01 00:00 KST부터 하루


def test_no_activity_gives_no_rows():
    assert summarize.agent_daily(FakeLogs({"time": [], "status": []}), "g", date(2026, 12, 1), sleep=lambda s: None) == []


def test_failed_query_raises():
    with pytest.raises(RuntimeError):
        summarize.agent_daily(FakeLogs({"time": [], "status": []}, statuses=("Failed",)), "g", date(2026, 12, 1),
                              sleep=lambda s: None)


def test_slow_query_is_stopped(monkeypatch):
    monkeypatch.setattr(summarize, "QUERY_WAIT_SECONDS", 3)
    logs = FakeLogs({"time": [], "status": []}, statuses=("Running",))
    with pytest.raises(TimeoutError):
        summarize.agent_daily(logs, "g", date(2026, 12, 1), sleep=lambda s: None)
    assert logs.stopped == ["q1"]
