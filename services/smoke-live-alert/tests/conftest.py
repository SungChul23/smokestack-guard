"""가짜 AWS 클라이언트(S3·SNS). 실제 AWS를 부르지 않는다."""
from __future__ import annotations

import io


class FakeS3:
    def __init__(self, objects: dict[str, bytes] | None = None):
        self.objects = dict(objects or {})  # {key: body} (버킷 하나)
        self.puts: list[dict] = []
        self.presigned: list[dict] = []

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, **_):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.encode("utf-8")
        self.puts.append({"Bucket": Bucket, "Key": Key, "Body": self.objects[Key]})

    def generate_presigned_url(self, ClientMethod, Params, ExpiresIn):
        self.presigned.append({"method": ClientMethod, "params": Params, "expires": ExpiresIn})
        return f"https://signed.example/{Params['Key']}?expires={ExpiresIn}"

    class exceptions:  # boto3 모양 흉내
        class NoSuchKey(Exception):
            def __init__(self, error_response=None, operation_name=None):
                super().__init__(operation_name)
                self.response = error_response

        class ClientError(Exception):
            def __init__(self, error_response=None, operation_name=None):
                super().__init__(operation_name)
                self.response = error_response


class FakeSNS:
    def __init__(self):
        self.published: list[dict] = []

    def publish(self, TopicArn, Subject, Message):
        self.published.append({"TopicArn": TopicArn, "Subject": Subject, "Message": Message})
        return {"MessageId": f"msg-{len(self.published)}"}
