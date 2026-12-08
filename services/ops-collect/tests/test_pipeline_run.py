import json
from datetime import date

from conftest import FakeS3

import summarize


def rec(**kw):
    return json.dumps(kw, indent=2).encode()


OBJECTS = {
    # 12-01 KST 03:01 시작 (UTC 11-30 18:01) — 실측 Silver
    "silver2/_runs/ktms/20261130T180131Z_jr_a.json": rec(
        table="tms_silver2.ktms", result="succeeded", range={"start": "2026-11-29", "end": "2026-11-30"},
        rows=518558, duplicate_keys=0, started_at="2026-11-30T18:01:31+00:00", finished_at="2026-11-30T18:02:36+00:00"),
    # 12-01 KST 03:34 — 합성 ML-ready 계약 검사
    "silver2/_runs/ktms_ml_ready_check/20261130T183418Z_r.json": rec(
        table="tms_silver2.ktms_synth_ml_ready", result="passed", violations=[], mode="observe",
        expect_source="ktms_synth", range={"start": "2026-11-29", "end": "2026-11-30"}, rows=7794,
        started_at="2026-11-30T18:34:18+00:00", finished_at="2026-11-30T18:34:30+00:00"),
    # 12-01 KST 16:00 (UTC 12-01 07:00) — 실측 ML-ready, data_source 칸 있음
    "silver2/_runs/ktms_ml_ready/20261201T070000Z_jr_b.json": rec(
        table="tms_silver2.ktms_ml_ready", data_source="ktms", result="succeeded", rows=396358,
        started_at="2026-12-01T07:00:00+00:00", finished_at="2026-12-01T07:02:15+00:00"),
    # 12-02 KST 03:01 (UTC 12-01 18:01) — 다음 날이라 빠져야 함
    "silver2/_runs/ktms/20261201T180131Z_jr_c.json": rec(
        table="tms_silver2.ktms", result="succeeded", rows=1, started_at="2026-12-01T18:01:31+00:00",
        finished_at="2026-12-01T18:02:00+00:00"),
}


def test_runs_of_the_kst_day_only():
    rows = summarize.pipeline_runs(FakeS3({"raw": dict(OBJECTS)}), "raw", date(2026, 12, 1))
    assert [r["source_key"].split("/")[2] for r in rows] == ["ktms", "ktms_ml_ready_check", "ktms_ml_ready"]
    silver, check, ml = rows
    assert (silver["kind"], silver["data_source"], silver["row_count"], silver["duplicate_keys"], silver["duration_s"]) == (
        "silver", "ktms", 518558, 0, 65.0)
    assert (silver["range_start"], silver["range_end"], silver["n_violations"]) == ("2026-11-29", "2026-11-30", None)
    assert (check["kind"], check["data_source"], check["result"], check["n_violations"], check["mode"]) == (
        "check", "ktms_synth", "passed", 0, "observe")
    assert (ml["kind"], ml["data_source"], ml["range_start"]) == ("ml_ready", "ktms", None)


def test_synthetic_silver_without_data_source_field():
    key = "silver2/_runs/ktms_synth/20261130T183054Z_jr_d.json"
    s3 = FakeS3({"raw": {key: rec(table="tms_silver2.ktms_synth", result="succeeded",
                                  started_at="2026-11-30T18:30:54+00:00", finished_at="2026-11-30T18:31:28+00:00")}})
    assert summarize.pipeline_runs(s3, "raw", date(2026, 12, 1))[0]["data_source"] == "ktms_synth"
