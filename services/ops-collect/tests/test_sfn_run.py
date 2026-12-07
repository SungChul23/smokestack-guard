from datetime import date, datetime, timedelta, timezone

import summarize

KST = timezone(timedelta(hours=9))
ARN = "arn:aws:states:ap-northeast-2:1:stateMachine:tms-inference"


def ex(name, start_h, status="SUCCEEDED", minutes=3, day=2):
    s = datetime(2026, 12, day, start_h, 0, tzinfo=KST)
    return {"executionArn": f"{ARN}:{name}", "name": name, "status": status, "startDate": s,
            **({"stopDate": s + timedelta(minutes=minutes)} if status != "RUNNING" else {})}


class FakeSfn:
    def __init__(self, pages):
        self.pages, self.calls, self.described = pages, 0, []

    def list_executions(self, **kw):
        page = self.pages[self.calls]
        self.calls += 1
        return {"executions": page, **({"nextToken": "t"} if self.calls < len(self.pages) else {})}

    def describe_execution(self, executionArn):
        self.described.append(executionArn)
        return {"error": "States.TaskFailed", "cause": "긴 원인 문장"}


def test_only_that_day_newest_first_stops_at_older_and_keeps_error_name_only():
    sfn = FakeSfn([
        [ex("next-day", 1, day=3), ex("b", 23, status="FAILED"), ex("a", 0)],
        [ex("old", 23, day=1), ex("never-read", 1, day=1)],
    ])
    rows = summarize.sfn_runs(sfn, [ARN], date(2026, 12, 2))
    assert [r["execution_name"] for r in rows] == ["a", "b"]
    a, b = rows
    assert a["status"] == "SUCCEEDED" and a["duration_s"] == 180 and a["error"] is None
    assert a["started_at"] == "2026-12-02 00:00:00" and a["state_machine"] == "tms-inference"
    assert b["error"] == "States.TaskFailed" and "cause" not in b
    assert sfn.calls == 2 and sfn.described == [f"{ARN}:b"]


def test_running_execution_has_no_stop():
    rows = summarize.sfn_runs(FakeSfn([[ex("r", 5, status="RUNNING")]]), [ARN], date(2026, 12, 2))
    assert rows[0]["stopped_at"] is None and rows[0]["duration_s"] is None
