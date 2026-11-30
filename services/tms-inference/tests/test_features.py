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
