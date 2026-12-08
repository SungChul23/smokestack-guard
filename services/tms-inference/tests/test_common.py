from datetime import datetime

import pytest

import common


def test_json_roundtrip_plain_and_gzip(fake_s3):
    for key in ("state/latest.json", "gold/features/dt=2026-11-30/r.json.gz"):
        uri = common.put_json(fake_s3, "b", key, {"a": 1, "한글": "값"})
        assert uri == f"s3://b/{key}"
        assert common.get_json(fake_s3, "b", key) == {"a": 1, "한글": "값"}


def test_missing_object_returns_default(fake_s3):
    assert common.get_json(fake_s3, "b", "none.json") is None
    assert common.get_json(fake_s3, "b", "none.json", default={}) == {}


def test_missing_from_boto_error_code(fake_s3):
    class NoSuchKey(Exception):
        response = {"Error": {"Code": "NoSuchKey"}}

    class Broken(Exception):
        response = {"Error": {"Code": "AccessDenied"}}

    class S3:
        def __init__(self, err):
            self.err = err

        def get_object(self, **_):
            raise self.err

    assert common.get_json(S3(NoSuchKey()), "b", "k") is None
    try:
        common.get_json(S3(Broken()), "b", "k")
    except Broken:
        pass
    else:
        raise AssertionError("접근 거부는 삼키면 안 된다")


def test_run_id_and_keys():
    rid = common.make_run_id(datetime(2026, 11, 30, 14, 30), "abcdef123456-exec")
    assert rid == "20261130T1430-abcdef12"
    assert common.gold_key("features", rid) == "gold/features/dt=2026-11-30/20261130T1430-abcdef12.json.gz"
    assert common.gold_key("predictions", rid, "nox_clf.json") == (
        "gold/predictions/dt=2026-11-30/20261130T1430-abcdef12/nox_clf.json"
    )
    assert common.split_uri("s3://bkt/a/b.json") == ("bkt", "a/b.json")


def test_stage_rank_order():
    assert [common.stage_rank(s) for s in common.STAGES] == [0, 1, 2, 3, 4]
    assert common.stage_rank(common.HOLD) is None  # 판단 보류는 순서 없음
    assert common.stage_rank(None) is None and common.stage_rank("모름") is None


def test_put_json_rejects_nan(fake_s3):
    try:
        common.put_json(fake_s3, "b", "k.json", {"x": float("nan")})
    except ValueError:
        pass
    else:
        raise AssertionError("NaN은 JSON null로 바꿔 넣어야 한다(계약 §2)")


def test_gold_key_rejects_unknown_kind():
    try:
        common.gold_key("raw", "20261130T1430-x")
    except ValueError:
        pass
    else:
        raise AssertionError("gold 아래 정해진 경로만")


@pytest.mark.parametrize("slot,info,want", [
    ("nox_clf", {"status": "ok", "uri": "s3://b/k"}, "s3://b/k"),
    ("nox_clf", {"status": "failed", "uri": "s3://b/k"}, None),
    ("sox_clf", {"status": "failed", "partial_status": "ok", "uri": "s3://b/k"}, "s3://b/k"),  # 완전 실패·부분 성공
    ("sox_clf", {"status": "failed", "partial_status": "failed"}, None),
    ("nox_reg", {"status": "failed", "partial_status": "ok", "uri": "s3://b/k"}, None),  # 부분 이력 슬롯이 아님
    ("nox_clf", {"status": "skipped"}, None),
])
def test_prediction_uri_same_rule_for_decide_and_save(slot, info, want):
    assert common.prediction_uri(slot, info) == want
