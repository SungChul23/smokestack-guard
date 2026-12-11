import json
from datetime import datetime, timezone

import pytest
from conftest import FakeS3, FakeSNS

from lambda_handler import parse_keys, process_key

BASE = "smoke-live/kooks2/"
KEY = BASE + "alerts/kooks2-pc-20261210T010000Z_7.json"
SENT = BASE + "alerts-sent/kooks2-pc-20261210T010000Z_7.json"
PHOTO = BASE + "snapshots/kooks2-pc-20261210T010000Z_7_alert.jpg"
CFG = {"bucket": "live", "topic_arn": "arn:aws:sns:ap-northeast-2:1:tms-smoke-live-alerts",
       "dashboard_url": "https://dashboard.example/cctv", "photo_seconds": 3600}
NOW = datetime(2026, 12, 10, 7, 39, 44, tzinfo = timezone.utc).timestamp()

REC = {
    "schema_version": 1, "type": "alert",
    "alert_id": "kooks2-pc-20261210T010000Z#7", "event_id": "kooks2-pc-20261210T010000Z#7",
    "run_id": "kooks2-pc-20261210T010000Z", "camera": "kooks2", "source": "Tata - Kooksfabriek 2",
    "start_at": "2026-12-10T07:39:31.500Z", "alert_at": "2026-12-10T07:39:41.500Z",
    "duration_s": 10.0, "max_area": 3.42, "conf_max": 0.611,
    "snapshot": "snapshots/kooks2-pc-20261210T010000Z_7_alert.jpg",
    "suppressed_since_last": 0, "time_source": "stream",
    "model": {"name": "S07", "conf": 0.30},
    "rule": {"min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}}

def s3_with(rec = REC, photo = True, sent = False):
    objects = {KEY: json.dumps(rec).encode("utf-8")}
    if photo:
        objects[PHOTO] = b"\xff\xd8jpg"
    if sent:
        objects[SENT] = b"{}"
    return FakeS3(objects)

def sqs_event(*keys):
    '''
        SQS 메시지 본문 = S3 알림 JSON. 키는 S3 알림처럼 URL 인코딩
    '''
    from urllib.parse import quote_plus
    return {"Records": [{"body": json.dumps({"Records": [{"s3": {"object": {"key": quote_plus(k, safe = "/")}}}]})}
                        for k in keys]}

# SQS 이벤트에서 객체 키를 꺼내 URL 디코딩 (#은 파일 이름에 없지만, 혹시 있는 + 나 %XX도 풀림)
def test_parse_keys():
    assert parse_keys(sqs_event(KEY)) == [KEY]
    assert parse_keys(sqs_event("smoke-live/kooks2/alerts/a b.json")) == ["smoke-live/kooks2/alerts/a b.json"]
    assert parse_keys({"Records": [{"body": json.dumps({"Event": "s3:TestEvent"})}]}) == []   # S3 시험 알림

# 정상: 메일 1통, 사진은 1시간 서명 URL, 보낸 뒤 표시를 씀
def test_sent():
    s3, sns = s3_with(), FakeSNS()
    assert process_key(KEY, s3, sns, CFG, NOW) == "sent"
    (msg,) = sns.published
    assert msg["TopicArn"] == CFG["topic_arn"] and msg["Subject"] == "[연기 경고] Tata - Kooksfabriek 2 16:39"
    assert "사진 (1시간 동안 열림): https://signed.example/" + PHOTO in msg["Message"]
    assert s3.presigned[0]["params"] == {"Bucket": "live", "Key": PHOTO} and s3.presigned[0]["expires"] == 3600
    (put,) = s3.puts
    assert put["Key"] == SENT
    marker = json.loads(put["Body"])
    assert marker == {"alert_id": REC["alert_id"], "sent_at": "2026-12-10T07:39:44.000Z", "message_id": "msg-1"}

# 보낸 표시가 이미 있으면 메일을 다시 보내지 않음 (같은 알림이 두 번 와도)
def test_duplicate():
    s3, sns = s3_with(sent = True), FakeSNS()
    assert process_key(KEY, s3, sns, CFG, NOW) == "duplicate"
    assert sns.published == [] and s3.puts == []

# 같은 키를 두 번 처리해도 메일은 1통
def test_twice_one_mail():
    s3, sns = s3_with(), FakeSNS()
    assert [process_key(KEY, s3, sns, CFG, NOW) for _ in range(2)] == ["sent", "duplicate"]
    assert len(sns.published) == 1

# alerts/…json이 아닌 키는 무시 (표시, 사진, 다른 경로)
def test_ignored():
    s3, sns = s3_with(), FakeSNS()
    for key in (SENT, PHOTO, BASE + "events/x_1.json", BASE + "alerts/x_1.txt", "other/alerts/x_1.json"):
        assert process_key(key, s3, sns, CFG, NOW) == "ignored"
    assert sns.published == []

# 사진이 아직 없거나 기록에 사진이 없으면 "사진: 없음"으로 보냄 (사진 때문에 막히지 않음)
def test_no_photo():
    s3, sns = s3_with(photo = False), FakeSNS()
    assert process_key(KEY, s3, sns, CFG, NOW) == "sent"
    assert "사진: 없음" in sns.published[0]["Message"] and s3.presigned == []
    s3, sns = s3_with(rec = {**REC, "snapshot": None}), FakeSNS()
    assert process_key(KEY, s3, sns, CFG, NOW) == "sent"
    assert "사진: 없음" in sns.published[0]["Message"]

# 모르는 schema_version이면 예외 (SQS가 다시 보내고, 계속 실패하면 DLQ로) — 메일·표시 없음
def test_unknown_schema():
    s3, sns = s3_with(rec = {**REC, "schema_version": 99}), FakeSNS()
    with pytest.raises(ValueError):
        process_key(KEY, s3, sns, CFG, NOW)
    assert sns.published == [] and s3.puts == []

# 발행이 실패하면 표시를 쓰지 않음 (다음 재시도에서 다시 보낼 수 있게)
def test_publish_fails_no_marker():
    class BrokenSNS(FakeSNS):
        def publish(self, **kw):
            raise RuntimeError("sns down")
    s3 = s3_with()
    with pytest.raises(RuntimeError):
        process_key(KEY, s3, BrokenSNS(), CFG, NOW)
    assert s3.puts == []