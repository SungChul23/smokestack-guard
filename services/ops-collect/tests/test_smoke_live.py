import io
import json
from datetime import UTC, date, datetime, timedelta, timezone

import smoke_live

KST = timezone(timedelta(hours=9))
DAY = date(2026, 12, 9)  # KST 12-09 = UTC 12-08 15:00 ~ 12-09 15:00
CAMS = {"kooks1": {"channel_arn": "arn:aws:ivs:r:1:channel/AAA", "name": "Tata - Kooksfabriek 1"},
        "kooks2": {"channel_arn": "arn:aws:ivs:r:1:channel/BBB", "name": "Tata - Kooksfabriek 2"}}


class FakeS3:
    """키 → (본문, LastModified). Delimiter·여러 쪽 나눔을 흉내 낸다."""

    def __init__(self, objects, page=2):
        self.objects, self.page, self.gets = objects, page, []

    def list_objects_v2(self, Bucket, Prefix, Delimiter=None, ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        if Delimiter:
            subs = sorted({Prefix + k[len(Prefix):].split(Delimiter, 1)[0] + Delimiter
                           for k in keys if Delimiter in k[len(Prefix):]})
            return {"CommonPrefixes": [{"Prefix": p} for p in subs], "IsTruncated": False}
        i = int(ContinuationToken or 0)
        part = keys[i:i + self.page]
        more = i + self.page < len(keys)
        return {"Contents": [{"Key": k, "LastModified": self.objects[k][1]} for k in part], "IsTruncated": more,
                **({"NextContinuationToken": str(i + self.page)} if more else {})}

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        return {"Body": io.BytesIO(self.objects[Key][0])}


class FakeSsm:
    def get_parameter(self, Name):
        return {"Parameter": {"Value": json.dumps(CAMS)}}


class FakeCw:
    def __init__(self, series):
        self.series, self.calls = series, []  # {(channel, metric, stat, period): {ts: v}}

    def get_metric_data(self, MetricDataQueries, StartTime, EndTime, ScanBy, NextToken=None):
        self.calls.append((StartTime, EndTime))
        res = []
        for q in MetricDataQueries:
            ms = q["MetricStat"]
            key = (ms["Metric"]["Dimensions"][0]["Value"], ms["Metric"]["MetricName"], ms["Stat"], ms["Period"])
            pts = sorted(self.series.get(key, {}).items())
            res.append({"Id": q["Id"], "Timestamps": [t for t, _ in pts], "Values": [v for _, v in pts]})
        if NextToken is None:  # 두 쪽으로 나눠 준다: 첫 쪽은 비우고 다음 쪽에 값
            return {"MetricDataResults": [{"Id": r["Id"], "Timestamps": [], "Values": []} for r in res], "NextToken": "n"}
        return {"MetricDataResults": res}


def kst(h, m=0, d=9):
    return datetime(2026, 12, d, h, m, tzinfo=KST)


def ev(n, confirmed, state="ended", **extra):
    run = "lab-pc-20261209T072744Z"
    return {"schema_version": 1, "type": "event", "state": state, "event_id": f"{run}#{n}", "run_id": run,
            "start_at": (confirmed - timedelta(seconds=1)).astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "confirmed_at": confirmed.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "area_at_confirm": 1.5, "snapshot": f"snapshots/{run}_{n}.jpg", **extra}


def test_load_cameras_keeps_order_and_channel_id():
    cams = smoke_live.load_cameras(FakeSsm(), "/p")
    assert list(cams) == ["kooks1", "kooks2"]
    assert cams["kooks2"] == {"channel_id": "BBB", "name": "Tata - Kooksfabriek 2"}


def test_events_only_confirmed_that_kst_day_and_skip_old_files():
    p = "smoke-live/kooks1/events/"
    objs = {
        p + "a.json": (json.dumps(ev(1, kst(0, 10), end_at="2026-12-08T15:10:09.000Z", duration_s=9.0,
                                     max_area=9.6, mean_area=4.2, ended_by="off")).encode(), kst(0, 11)),
        p + "b.json": (json.dumps(ev(2, kst(23, 59), state="confirmed")).encode(), kst(23, 59)),
        p + "c.json": (json.dumps(ev(3, kst(0, 5, d=10))).encode(), kst(0, 6, d=10)),  # 다음 날 확정
        p + "old.json": (b"{not read", kst(12, d=8)),  # 그날 전에 끝난 파일은 열지 않는다
    }
    s3 = FakeS3(objs)
    rows = smoke_live.events(s3, "live", "kooks1", DAY)
    assert [r["event_id"][-2:] for r in rows] == ["#1", "#2"]
    a = rows[0]
    assert a["confirmed_at"] == "2026-12-09 00:10:00" and a["end_at"] == "2026-12-09 00:10:09"
    assert a["max_area"] == 9.6 and a["ended_by"] == "off" and a["has_snapshot"] == 1
    assert "snapshot" not in a and rows[1]["end_at"] is None and rows[1]["state"] == "confirmed"
    assert p + "old.json" not in s3.gets


def test_analysis_minutes_counts_kst_day_across_utc_dates_and_runs():
    b = "smoke-live/kooks1/runs/"
    objs = {f"{b}lab-pc-20261208T100000Z/run.json": (b"{}", kst(19, d=8))}
    for stamp in ("20261208T1459", "20261208T1500", "20261208T1501", "20261209T1459", "20261209T1500"):
        objs[f"{b}lab-pc-20261208T100000Z/series/{stamp}.jsonl"] = (b"", kst(0))
    objs[f"{b}lab-pc-20261209T072744Z/series/20261209T1501.jsonl"] = (b"", kst(0))  # 다음 날(KST 00:01)
    objs[f"{b}lab-pc-20261209T072744Z/series/20261209T0730.jsonl"] = (b"", kst(0))
    objs[f"{b}lab-pc-20261209T072744Z/series/20261209T0731.jsonl"] = (b"", kst(0))
    objs[f"{b}lab-pc-20261210T000000Z/series/20261210T0000.jsonl"] = (b"", kst(9, d=10))  # 그날 뒤 시작: 건너뜀
    minutes, runs = smoke_live.analysis_minutes(FakeS3(objs), "live", "kooks1", DAY)
    # 15:00·15:01(12-08 UTC)·14:59(12-09 UTC) + 07:30·07:31 = 5분, run 2개
    assert (minutes, runs) == (5, 2)


def test_collect_metrics_daily_efficiency_and_5m_rows():
    t0 = kst(16, 30).astimezone(UTC)
    m1 = lambda k: t0 + timedelta(minutes=k)
    series = {
        ("AAA", "LiveInputTime", "Sum", 60): {m1(0): 60, m1(1): 60, m1(2): 60, m1(3): 30},
        ("AAA", "ConcurrentViews", "Maximum", 60): {m1(0): 0, m1(1): 2, m1(2): 1, m1(3): 0},
        ("AAA", "ConcurrentViews", "Maximum", 300): {t0: 2},
        ("AAA", "ConcurrentViews", "Average", 300): {t0: 0.756},
        ("AAA", "LiveInputTime", "Sum", 300): {t0: 210},
        ("AAA", "LiveDeliveredTime", "Sum", 300): {t0: 180},
    }
    cw = FakeCw(series)
    out = smoke_live.collect(FakeS3({}), cw, FakeSsm(), "live", "/p", DAY)
    d1, d2 = out["smoke_live_daily"]
    assert d1 == {"live_date": "2026-12-09", "camera": "kooks1", "camera_name": "Tata - Kooksfabriek 1",
                  "analysis_minutes": 0, "runs": 0, "events_confirmed": 0, "max_area": None,
                  "broadcast_s": 210, "watched_broadcast_s": 120, "delivered_s": 180, "peak_views": 2}
    assert d2["broadcast_s"] == 0 and d2["peak_views"] == 0
    assert out["smoke_viewers_5m"] == [{"view_date": "2026-12-09", "camera": "kooks1", "bucket_at": "2026-12-09 16:30:00",
                                        "views_max": 2, "views_avg": 0.76, "input_s": 210, "delivered_s": 180}]
    assert out["smoke_event"] == []
    assert len(cw.calls) == 2 and cw.calls[0] == (kst(0), kst(0, d=10))
