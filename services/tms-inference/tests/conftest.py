"""시험 도구 (spec 019). 실제 원본 값은 쓰지 않는다."""
from __future__ import annotations

import io

import pytest


class FakeS3:
    """메모리 dict 가짜 S3. 없는 키는 KeyError (common.get_json이 '없음'으로 본다)."""

    def __init__(self):
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket, Key, Body=b"", ContentType=None):
        self.objects[(Bucket, Key)] = Body if isinstance(Body, bytes) else Body.encode("utf-8")
        return {}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, Bucket, Prefix=""):
        keys = sorted(k for b, k in self.objects if b == Bucket and k.startswith(Prefix))
        yield {"Contents": [{"Key": k} for k in keys]}


@pytest.fixture
def fake_s3():
    return FakeS3()
