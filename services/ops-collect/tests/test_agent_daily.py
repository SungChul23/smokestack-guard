from datetime import date, datetime, timedelta, timezone

DAY = date.today() - timedelta(days=1)  # 서버 로그 보관 기간(14일) 안의 날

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
    rows = summarize.agent_daily(logs, "/tms/app/agent", DAY, sleep=lambda s: None)
    assert rows == [
        {"activity_date": DAY.isoformat(), "event": "agent_ask", "n": 12, "n_blocked": 2, "n_error": 1,
         "latency_ms_avg": 3200.5, "latency_ms_p95": 8100.0},
        {"activity_date": DAY.isoformat(), "event": "agent_guard", "n": 4, "n_blocked": 3, "n_error": 0,
         "latency_ms_avg": 250.0, "latency_ms_p95": 400.0},
    ]
    q = logs.started[0]
    assert q["group"] == "/tms/app/agent"
    kst_midnight = int(datetime(DAY.year, DAY.month, DAY.day, tzinfo=timezone(timedelta(hours=9))).timestamp())
    assert q["start"] == kst_midnight and q["end"] - q["start"] == 86399  # 그날 00:00 KST부터 하루


def test_no_activity_gives_no_rows():
    assert summarize.agent_daily(FakeLogs({"time": [], "status": []}), "g", DAY, sleep=lambda s: None) == []


def test_failed_query_raises():
    with pytest.raises(RuntimeError):
        summarize.agent_daily(FakeLogs({"time": [], "status": []}, statuses=("Failed",)), "g", DAY,
                              sleep=lambda s: None)


def test_slow_query_is_stopped(monkeypatch):
    monkeypatch.setattr(summarize, "QUERY_WAIT_SECONDS", 3)
    logs = FakeLogs({"time": [], "status": []}, statuses=("Running",))
    with pytest.raises(TimeoutError):
        summarize.agent_daily(logs, "g", DAY, sleep=lambda s: None)
    assert logs.stopped == ["q1"]


def test_days_past_log_retention_give_no_rows_without_query():
    logs = FakeLogs({"time": TIME, "status": STATUS})
    old_day = date.today() - __import__("datetime").timedelta(days=summarize.AGENT_LOG_RETENTION_DAYS + 1)
    assert summarize.agent_daily(logs, "g", old_day, sleep=lambda s: None) == []
    assert logs.started == []  # 조회하지 않는다


def test_retention_boundary_error_gives_no_rows():
    class MalformedQueryException(Exception):
        pass

    class BoundaryLogs(FakeLogs):
        def start_query(self, **kw):
            raise MalformedQueryException("Query's end date and time is either before the log groups creation time "
                                          "or exceeds the log groups log retention settings")

    assert summarize.agent_daily(BoundaryLogs({}), "g", date.today(), sleep=lambda s: None) == []
