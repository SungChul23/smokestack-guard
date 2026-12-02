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
        "source_outage_slots": 0, "ours_expected": 48, "ours_missing": 1,
        "folders_in_day": 48, "inspect_fail": 0, "meta_missing": 0, "raw_missing": 0,
        "generated_at": "2026-12-02T00:00:45+00:00",
        "source_key": "reports/missing_rate/date=2026-12-01/report.json",
    }]


def test_missing_report_gives_no_row():
    assert summarize.collect_daily(FakeS3({"raw": {}}), "raw", date(2026, 12, 1)) == []


def test_source_outage_slots_are_counted_apart_not_removed():
    report = json.dumps({
        "target_date_kst": "2026-11-30", "generated_at": "x", "folders_in_day": 27,
        "slots": {"expected": 48, "missing_count": 3,
                  "missing": ["2026-11-30 08:30", "2026-11-30 09:00", "2026-11-30 12:00"]},
    }).encode()
    s3 = FakeS3({"raw": {"reports/missing_rate/date=2026-11-30/report.json": report}})
    [row] = summarize.collect_daily(s3, "raw", date(2026, 11, 30), outages=[("2026-11-27 17:30", "2026-11-30 09:00")])
    assert row["missing_count"] == 3 and row["expected"] == 48  # 원래 숫자는 그대로
    assert row["source_outage_slots"] == 2  # 08:30·09:00(끝 포함)
    assert (row["ours_missing"], row["ours_expected"]) == (1, 46)


def test_registered_outages_file_is_valid():
    for start, end in summarize.load_outages():
        assert len(start) == len(end) == 16 and start <= end
