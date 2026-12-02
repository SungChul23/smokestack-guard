"""피처·판정 대상 (T021). 가짜 Bronze → 012 읽기 → C to_silver → C to_inference_features."""
from datetime import UTC, datetime, timedelta

from ktms_cases import put_snapshot, stack_item

import common
import features

A = ("서울특별시", "가나다발전", "001")  # 8칸 모두 ok → 추론 대상
B = ("부산광역시", "라마바소각", "002")  # 2칸뿐 → 데이터 부족
C = ("대구광역시", "사아자제철", "003")  # 기준 시각에 기기점검
D = ("인천광역시", "차카타화력", "004")  # 기준 시각에 행 없음(끊김)
SLOT0 = datetime(2026, 11, 30, 10, 0)  # KST
NOW = datetime(2026, 11, 30, 4, 45, tzinfo=UTC)  # KST 13:45


def _bronze(s3):
    for i in range(8):
        kst = SLOT0 + timedelta(minutes=30 * i)
        ts = kst.strftime("%Y-%m-%d %H:%M")
        items = [stack_item(*A, ts, nox=str(50 + 5 * i), sox="30")]
        if i >= 6:
            items.append(stack_item(*B, ts, nox="40"))
        items.append(stack_item(*C, ts, nox="기기점검" if i == 7 else "20"))
        if i <= 4:
            items.append(stack_item(*D, ts, sox="10"))
        put_snapshot(s3, common.RAW_BUCKET, kst - timedelta(hours=9) + timedelta(minutes=10), items)
    # 표지 없는 폴더는 읽지 않는다
    put_snapshot(s3, common.RAW_BUCKET, datetime(2026, 11, 30, 4, 42, tzinfo=UTC),
                 [stack_item(*A, "2026-11-30 14:00", nox="99")], success=False)


def _by_key(rows):
    return {(r["stack_key"].split("|")[2], r["item"]): r for r in rows}


def test_targets_keep_every_stack_item_with_reason(fake_s3):
    _bronze(fake_s3)
    out = features.handler({"execution": "abcdef12-run"}, s3=fake_s3, now=NOW)
    assert out["as_of"] == "2026-11-30T13:30:00" and out["run_id"] == "20261130T1330-abcdef12"
    body = common.get_json(fake_s3, *common.split_uri(out["features_uri"]))
    rows = _by_key(body["rows"])
    assert set(rows) == {("001", "nox"), ("001", "sox"), ("002", "nox"), ("003", "nox"), ("004", "sox")}
    assert out["n_targets"] == 5 and out["n_eligible"] == 2

    a = rows[("001", "nox")]
    assert a["stack_key"] == "서울특별시|가나다발전|001" and a["status"] == "ok"
    assert a["inference_eligible"] is True and a["ratio_pct"] == 85.0
    assert list(a["features"]) == common.FEATURE_COLUMNS
    assert a["features"]["ratio_lag_150m"] == 60.0 and a["features"]["ratio_diff_30m"] == 5.0

    b = rows[("002", "nox")]
    assert b["status"] == "ok" and b["inference_eligible"] is False  # 6칸 미만이지만 버리지 않음

    c = rows[("003", "nox")]
    assert c["status"] == "inspection" and c["ratio_pct"] is None and c["features"] is None

    d = rows[("004", "sox")]
    assert d["status"] == features.MISSING and d["inference_eligible"] is False


def test_nan_features_become_null(fake_s3):
    _bronze(fake_s3)
    out = features.handler({"execution": "x"}, s3=fake_s3, now=NOW)
    b = _by_key(common.get_json(fake_s3, *common.split_uri(out["features_uri"]))["rows"])[("002", "nox")]
    assert b["features"]["ratio_lag_150m"] is None  # NaN이 아니라 null


def test_empty_window_returns_zero(fake_s3):
    out = features.handler({"execution": "x"}, s3=fake_s3, now=NOW)
    assert out == {"run_id": None, "as_of": None, "features_uri": None, "n_targets": 0, "n_eligible": 0}


def test_sox_partial_history_evidence():
    import pandas as pd

    as_of = pd.Timestamp("2026-11-30 13:30")
    ok = lambda ratio, limit=50.0: {"status": "ok", "value": ratio / 100 * limit, "limit": limit, "ratio": ratio / 100}
    slots = {as_of: ok(60), as_of - pd.Timedelta(minutes=30): ok(58), as_of - pd.Timedelta(minutes=60): ok(55),
             as_of - pd.Timedelta(minutes=90): {"status": "inspection", "value": float("nan"), "limit": 50.0, "ratio": float("nan")},
             as_of - pd.Timedelta(minutes=150): ok(50)}
    h = features.partial_history(slots, as_of)
    assert [x is None for x in h] == [False, False, False, True, True, False]  # 점검 칸·없는 칸은 null
    assert h[0] == {"as_of": "2026-11-30T13:30:00+09:00", "ratio_pct": 60.0, "measure_value": 30.0,
                    "standard_value": 50.0, "status": "ok", "unit": "ppm"}
    # E가 거부할 모양이면 붙이지 않음
    assert features.partial_history({**slots, as_of: ok(95)}, as_of) is None                       # 현재 90% 이상
    assert features.partial_history({k: v for k, v in slots.items() if k != as_of - pd.Timedelta(minutes=30)}, as_of) is None  # 30분 전 없음
    assert features.partial_history({**slots, as_of - pd.Timedelta(minutes=60): ok(55, limit=60.0)}, as_of) is None  # 기준치 바뀜
    full = {as_of - pd.Timedelta(minutes=30 * i): ok(60) for i in range(6)}
    assert features.partial_history(full, as_of) is None                                            # 빈칸 없음 = 완전 이력


def test_partial_history_attached_only_to_sox(fake_s3):
    # SOx D(004)는 10:00~12:00만 있어 기준 시각 13:30에 행이 없음 → missing, history 없음
    # SOx를 6칸 미달로 만들기: A의 sox를 13:00·13:30만 남기는 Bronze
    for i in range(8):
        kst = SLOT0 + timedelta(minutes=30 * i)
        ts = kst.strftime("%Y-%m-%d %H:%M")
        items = [stack_item(*A, ts, nox=str(50 + 5 * i), sox="30" if i in (0, 1, 3, 6, 7) else None)]
        put_snapshot(fake_s3, common.RAW_BUCKET, kst - timedelta(hours=9) + timedelta(minutes=10), items)
    out = features.handler({"execution": "x"}, s3=fake_s3, now=NOW)
    rows = _by_key(common.get_json(fake_s3, *common.split_uri(out["features_uri"]))["rows"])
    sox = rows[("001", "sox")]
    assert sox["inference_eligible"] is False and out["n_partial"] == 1
    assert [x is None for x in sox["history"]] == [False, False, True, True, False, True]
    # 피처의 lag와 history 값이 정확히 같아야 E 검사를 통과한다
    assert sox["features"]["ratio_lag_30m"] == sox["history"][1]["ratio_pct"]
    assert sox["features"]["ratio_lag_120m"] == sox["history"][4]["ratio_pct"]
    assert sox["features"]["ratio_lag_60m"] is None
    assert "history" not in rows[("001", "nox")]
