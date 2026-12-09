"""가짜 AWS 클라이언트 (S3·CloudWatch Logs·비용 탐색기). 실제 AWS를 부르지 않는다."""
from __future__ import annotations

import io

import pytest


class FakeS3:
    def __init__(self, objects: dict[str, dict[str, bytes]] | None = None):
        self.objects = objects or {}  # {bucket: {key: body}}
        self.puts: list[dict] = []

    def get_object(self, Bucket, Key):
        try:
            return {"Body": io.BytesIO(self.objects[Bucket][Key])}
        except KeyError:
            raise self.exceptions.NoSuchKey({"Error": {"Code": "NoSuchKey"}}, "GetObject") from None

    def list_objects_v2(self, Bucket, Prefix, **_):
        keys = sorted(k for k in self.objects.get(Bucket, {}) if k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in keys], "IsTruncated": False}

    def put_object(self, Bucket, Key, Body, **_):
        self.objects.setdefault(Bucket, {})[Key] = Body
        self.puts.append({"Bucket": Bucket, "Key": Key, "Body": Body})

    class exceptions:  # boto3 모양 흉내
        class NoSuchKey(Exception):
            def __init__(self, error_response=None, operation_name=None):
                super().__init__(operation_name)
                self.response = error_response


@pytest.fixture
def fake_s3():
    return FakeS3()


ENV = {"RAW_BUCKET": "raw", "OPS_BUCKET": "ops", "AGENT_LOG_GROUP": "/tms/app/agent",
       "STATE_MACHINE_ARNS": "arn:aws:states:r:1:stateMachine:a",
       "LIVE_BUCKET": "live", "SMOKE_CAMERAS_PARAM": "/tms/app/config/smoke-live-cameras"}
