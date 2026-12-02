import json
from datetime import date

from conftest import FakeS3

import summarize

# 원본과 같은 여러 줄(들여쓴) JSON
REPORT = json.dumps({
    "target_date_kst": "2026-12-01", "generated_at": "2026-12-02T00:00:45+00:00", "folders_in_day": 48,
    "slots": {"expected": 48, "missing_count": 1, "missing": ["2026-12-01 03:30"]},
    "inspect_fail": 0, "meta_missing": 0, "raw_missing": 0,
}, indent=2).encode()


def test_multiline_report_becomes_one_row():
    s3 = FakeS3({"raw": {"reports/missing_rate/date=2026-12-01/report.json": REPORT}})
    rows = summarize.collect_daily(s3, "raw", date(2026, 12, 1))
    assert rows == [{
        "target_date": "2026-12-01", "expected": 48, "missing_count": 1, "missing_rate": 1 / 48,
        "folders_in_day": 48, "inspect_fail": 0, "meta_missing": 0, "raw_missing": 0,
        "generated_at": "2026-12-02T00:00:45+00:00",
        "source_key": "reports/missing_rate/date=2026-12-01/report.json",
    }]


def test_missing_report_gives_no_row():
    assert summarize.collect_daily(FakeS3({"raw": {}}), "raw", date(2026, 12, 1)) == []
