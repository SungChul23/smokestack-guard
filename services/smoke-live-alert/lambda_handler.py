'''
- 연기 경고 메일 Lambda
- S3 alerts/<event_file>.json 생성 알림 -> SQS -> 이 함수 -> SNS 이메일
- 같은 알림이 두 번 와도 메일은 한 번: alerts-sent/<event-file>.json 표시로 막음
- 실패하면 예외를 그대로 올림 -> SQS가 다시 보내고, 3번 실패하면 DLQ
- 표준 라이브러리 + boto3만. 로그에는 요약만
'''
import json
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import unquote_plus

from alert_mail import build_mail

SCHEMA_VERSION = 1
KEY_RE = re.compile(r"^(smoke-live/[^/]+/)alerts/([^/]+)\.json$")
MISSING = ("404", "NoSuchKey", "NotFound")
_clients = {}

def parse_keys(event):
    '''
        SQS 이벤트 -> S3 객체 키 목록. 메시지 본문이 S3 알림 JSON이고 키는 URL 인코딩되어 있음
        S3 시험 알림처럼 Records가 없는 본문은 건너뜀
    '''
    keys = []
    for msg in event.get("Records", []):
        body = json.loads(msg["body"])
        for rec in body.get("Records", []):
            keys.append(unquote_plus(rec["s3"]["object"]["key"]))
    return keys

def _exists(s3, bucket, key):
    '''
        객체가 있으면 True, 없으면 False. 다른 오류는 그대로 올림
    '''
    try:
        s3.head_object(Bucket = bucket, Key = key)
        return True
    except s3.exceptions.ClientError as e:
        if str(e.response.get("Error", {}).get("Code")) in MISSING:
            return False
        raise

def _photo_url(s3, cfg, base, record):
    '''
        경고 사진 서명 URL. 기록에 사진이 없거나 아직 안 올라왔으면 None -> 메일에 "사진: 없음"
    '''
    if not record.get("snapshot"):
        return None
    key = base + record["snapshot"]
    try:
        if not _exists(s3, cfg["bucket"], key):
            return None
    except Exception:
        return None
    return s3.generate_presigned_url("get_object", Params = {"Bucket": cfg["bucket"], "Key": key}, ExpiresIn = cfg["photo_seconds"])

def _iso(epoch):
    '''
        epoch초 -> "2026-12-10T07:39:44.000Z"
    '''
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

def process_key(key, s3, sns, cfg, now):
    '''
        키 하나 처리 -> "snet" | "duplicate" | "ignored"
        cfg: bucket, topic_arn, dashboard_url, photo_seconds
    '''
    m = KEY_RE.match(key)
    if not m:
        return "ignored"
    base, name = m.group(1), m.group(2)
    sent_key = f"{base}alerts-sent/{name}.json"

    if _exists(s3, cfg["bucket"], sent_key):
        return "duplicate"

    body = s3.get_object(Bucket = cfg["bucket"], Key = key)["Body"].read()
    record = json.loads(body)
    if record.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"모르는 schema_version: {record.get('schema_version')!r} ({key})")

    subject, message = build_mail(record, _photo_url(s3, cfg, base, record), cfg["dashboard_url"], now, 
                                  photo_seconds = cfg["photo_seconds"])
    resp = sns.publish(TopicArn = cfg["topic_arn"], Subject = subject, Message = message)

    marker = {"alert_id": record["alert_id"], "sent_at": _iso(now), "message_id": resp["MessageId"]}
    s3.put_object(Bucket = cfg["bucket"], Key = sent_key, Body = json.dumps(marker).encode("utf-8"), ContentType = "application/json")
    return "sent"

def _config():
    '''
        환경 변수 -> cfg
    '''
    return {"bucket": os.environ["BUCKET"], "topic_arn": os.environ["TOPIC_ARN"],
        "dashboard_url": os.environ.get("DASHBOARD_URL", ""),
        "photo_seconds": int(os.environ.get("PHOTO_URL_SECONDS", "3600"))}

def handler(event, context):
    '''
        Lambda 진입점. 배치 1건이라 실패하면 예외로 그 메시지만 다시 처리됨
    '''
    import boto3
    if not _clients:
        _clients["s3"], _clients["sns"] = boto3.client("s3"), boto3.client("sns")
    cfg = _config()
    results = []
    for key in parse_keys(event):
        started = time.time()
        result = process_key(key, _clients["s3"], _clients["sns"], cfg, started)
        results.append(result)
        print(json.dumps({"key": key, "result": result, "ms": int((time.time() - started) * 1000)},
                         ensure_ascii = False))   # 요약만
    return {"results": results}