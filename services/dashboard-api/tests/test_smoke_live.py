"""실시간 연기 분석 시연 라우트 (spec 105 T032·T037). S3·SSM은 가짜 객체로 대신한다."""

import json
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app import smoke_live
from app.main import app
from tests.test_auth import cognito as _cognito  # noqa: F401  (autouse 픽스처)
from tests.test_auth import token

client = TestClient(app)
NOW = smoke_live.epoch("2026-12-07T01:40:10.000Z")
RUN = "lab-pc-20261207T013353Z"
OLD_RUN = "lab-pc-20261206T120000Z"
VID = "3f2b8c1e-9d4a-4b6e-8f10-2a7c5e9b1d34"
ARN = "arn:aws:ivs:ap-northeast-2:952900391026:channel/test"
PLAY = "https://abc.us-west-2.playback.live-video.net/api/video/v1/test.m3u8"
EC_KEY = ec.generate_private_key(ec.SECP384R1())  # 테스트용 키 쌍
EC_PEM = EC_KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()


def member(**over):
    return {"Authorization": f"Bearer {token(**{'cognito:groups': ['members']} | over)}"}


class NoSuchKey(Exception):
    pass


class FakeS3:
    """가짜 S3: objects = {경로: 본문}. 부른 횟수를 센다"""

    exceptions = SimpleNamespace(NoSuchKey=NoSuchKey)

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.calls = {"list": 0, "get": 0}
        self.puts: list[dict] = []

    def put(self, key, obj):
        text = obj if isinstance(obj, str) else json.dumps(obj)
        self.objects[key] = text.encode("utf-8")

    def list_objects_v2(self, Bucket, Prefix, **kw):  # noqa: N803  (boto3 인자 이름)
        self.calls["list"] += 1
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        return {"Contents": [{"Key": k, "ETag": f'"{hash(self.objects[k])}"'} for k in keys]}

    def get_object(self, Bucket, Key):  # noqa: N803
        self.calls["get"] += 1
        if Key not in self.objects:
            raise NoSuchKey(Key)
        return {"Body": SimpleNamespace(read=lambda: self.objects[Key])}

    def put_object(self, **kw):
        self.puts.append(kw)

    def generate_presigned_url(self, op, Params, ExpiresIn):  # noqa: N803
        return f"https://signed.example/{Params['Key']}?exp={ExpiresIn}"


class FakeSSM:
    def __init__(self):
        self.calls = 0

    def get_parameter(self, Name, WithDecryption):  # noqa: N803
        self.calls += 1
        return {"Parameter": {"Value": EC_PEM}}


@pytest.fixture
def aws(monkeypatch):
    s3, ssm = FakeS3(), FakeSSM()
    monkeypatch.setattr(smoke_live, "_s3", lambda: s3)
    monkeypatch.setattr(smoke_live, "_ssm", lambda: ssm)
    monkeypatch.setattr(smoke_live, "_now", lambda: NOW)
    smoke_live._lists.clear()
    smoke_live._bodies.clear()
    smoke_live._private_key.cache_clear()
    for k, v in {
        "SMOKE_LIVE_BUCKET": "smokestack-vision-live-952900391026",
        "SMOKE_LIVE_PREFIX": "smoke-live/",
        "SMOKE_LIVE_CHANNEL_ARN": ARN,
        "SMOKE_LIVE_PLAYBACK_URL": PLAY,
        "SMOKE_LIVE_PLAYBACK_KEY_PARAM": "/tms/smoke-live/playback-private-key",
        "APP_ORIGIN": "https://tms.example.com",
    }.items():
        monkeypatch.setenv(k, v)
    return SimpleNamespace(s3=s3, ssm=ssm)


def heartbeat(at="2026-12-07T01:40:00.120Z", run=RUN):
    return {"schema_version": 1, "type": "heartbeat", "run_id": run, "at": at, "active": False}


def event(run, n, state="ended", snapshot=True):
    eid = f"{run}#{n}"
    return {
        "type": "event",
        "state": state,
        "event_id": eid,
        "run_id": run,
        "snapshot": f"snapshots/{run}_{n}.jpg" if snapshot else None,
    }


def line(at, area=1.0):
    return json.dumps(
        {
            "at": at,
            "area": area,
            "n": 1,
            "active": True,
            "event_id": None,
            "boxes": [[0.5, 0.5, 0.1, 0.1]],
            "polys": [[[0.4, 0.4], [0.6, 0.4], [0.5, 0.6]]],
        }
    )


# ── 순수 함수 ────────────────────────────────────────────────────────


def test_event_order_is_run_start_then_number():
    keys = [f"events/{RUN}_2.json", f"events/{OLD_RUN}_9.json", f"events/{RUN}_10.json"]
    assert sorted(keys, key=smoke_live.event_order) == [keys[1], keys[0], keys[2]]  # 10 > 2 (숫자)


def test_iso_round_trip():
    assert (
        smoke_live.iso(smoke_live.epoch("2026-12-07T01:40:00.120Z")) == "2026-12-07T01:40:00.120Z"
    )


# ── 회원만 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/status"),
        ("get", "/events"),
        ("get", "/series"),
        ("post", "/viewer"),
        ("get", "/playback-token"),
    ],
)
def test_routes_need_login_and_membership(aws, method, path):
    url = "/api/smoke-live" + path
    body = {"json": {"view_session_id": VID}} if method == "post" else {}
    assert getattr(client, method)(url, **body).status_code == 401
    r = getattr(client, method)(url, headers={"Authorization": f"Bearer {token()}"}, **body)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_member"


# ── 상태 (T037) ──────────────────────────────────────────────────────


def test_status_paused_rule(aws):
    r = client.get("/api/smoke-live/status", headers=member())
    assert r.json() == {"paused": True}  # 작업자를 한 번도 켜지 않음
    aws.s3.put("smoke-live/status/latest.json", heartbeat())
    d = client.get("/api/smoke-live/status", headers=member()).json()
    assert d["paused"] is False and d["run_id"] == RUN  # 10초 전 heartbeat
    aws.s3.put("smoke-live/status/latest.json", heartbeat(at="2026-12-07T01:39:39.000Z"))
    assert client.get("/api/smoke-live/status", headers=member()).json()["paused"] is True  # 31초


# ── 이벤트 ───────────────────────────────────────────────────────────


def test_events_newest_run_first_with_snapshot_url(aws):
    aws.s3.put(f"smoke-live/events/{OLD_RUN}_5.json", event(OLD_RUN, 5))
    for n in (1, 2, 10):
        aws.s3.put(f"smoke-live/events/{RUN}_{n}.json", event(RUN, n, snapshot=n != 2))
    d = client.get("/api/smoke-live/events", params={"limit": 3}, headers=member()).json()
    assert [e["event_id"] for e in d["events"]] == [f"{RUN}#10", f"{RUN}#2", f"{RUN}#1"]
    assert d["events"][0]["snapshot_url"].startswith(
        f"https://signed.example/smoke-live/snapshots/{RUN}_10.jpg"
    )
    assert "snapshot_url" not in d["events"][1]  # 사진이 없는 이벤트
    r = client.get("/api/smoke-live/events", params={"limit": 0}, headers=member())
    assert r.status_code == 422  # 1~50


def test_events_are_cached_and_only_changed_files_are_read(aws):
    for n in (1, 2):
        aws.s3.put(f"smoke-live/events/{RUN}_{n}.json", event(RUN, n))
    client.get("/api/smoke-live/events", headers=member())
    client.get("/api/smoke-live/events", headers=member())
    assert aws.s3.calls == {"list": 1, "get": 2}  # 2초 안에는 목록·본문 모두 다시 받지 않음
    aws.s3.put(f"smoke-live/events/{RUN}_2.json", event(RUN, 2, state="confirmed"))
    smoke_live._lists.clear()  # 2초가 지남
    d = client.get("/api/smoke-live/events", headers=member()).json()
    assert aws.s3.calls == {"list": 2, "get": 3}  # 바뀐 파일 하나만 다시
    assert d["events"][0]["state"] == "confirmed"


# ── 시계열 ───────────────────────────────────────────────────────────


def test_series_last_minutes_of_current_run_without_shapes(aws):
    aws.s3.put("smoke-live/status/latest.json", heartbeat())
    folder = f"smoke-live/runs/{RUN}/series/"
    aws.s3.put(folder + "20261207T0133.jsonl", line("2026-12-07T01:33:59.000Z") + "\n")
    aws.s3.put(folder + "20261207T0138.jsonl", line("2026-12-07T01:38:30.000Z") + "\n")
    aws.s3.put(
        folder + "20261207T0139.jsonl",
        "\n".join(line(f"2026-12-07T01:39:{s:02d}.000Z") for s in (0, 30)) + "\n",
    )
    d = client.get("/api/smoke-live/series", params={"minutes": 1}, headers=member()).json()
    assert d["run_id"] == RUN
    assert [x["at"] for x in d["lines"]] == [
        "2026-12-07T01:38:30.000Z",
        "2026-12-07T01:39:00.000Z",
        "2026-12-07T01:39:30.000Z",
    ]  # 마지막 줄 기준 1분
    assert "polys" not in d["lines"][0] and d["lines"][0]["area"] == 1.0
    full = client.get(
        "/api/smoke-live/series", params={"minutes": 1, "shapes": True}, headers=member()
    ).json()
    assert full["lines"][0]["polys"]


def test_series_before_any_run_is_empty(aws):
    d = client.get("/api/smoke-live/series", headers=member()).json()
    assert d == {"run_id": None, "lines": []}


# ── 시청 신호 ────────────────────────────────────────────────────────


def test_viewer_writes_signal_with_server_time(aws):
    r = client.post(
        "/api/smoke-live/viewer", json={"view_session_id": VID.upper()}, headers=member()
    )
    assert r.status_code == 200
    put = aws.s3.puts[0]
    assert put["Key"] == f"smoke-live/control/viewers/{VID}.json"  # 소문자 표준 모양
    assert json.loads(put["Body"]) == {"view_session_id": VID, "at": "2026-12-07T01:40:10.000Z"}
    assert "user-1" not in put["Body"].decode()  # 사용자 정보를 쓰지 않음


@pytest.mark.parametrize("bad", ["not-a-uuid", "../../status/latest", ""])
def test_viewer_rejects_non_uuid(aws, bad):
    r = client.post("/api/smoke-live/viewer", json={"view_session_id": bad}, headers=member())
    assert r.status_code == 400 and not aws.s3.puts


# ── 재생 토큰 ────────────────────────────────────────────────────────


def test_playback_token_is_es384_signed(aws):
    d = client.get("/api/smoke-live/playback-token", headers=member()).json()
    assert d["url"].startswith(PLAY + "?token=")
    tok = d["url"].split("?token=", 1)[1]
    claims = jwt.decode(
        tok, EC_KEY.public_key(), algorithms=["ES384"], options={"verify_exp": False}
    )  # 가짜 시계 기준이라 만료 검사는 따로
    assert claims["aws:channel-arn"] == ARN
    assert claims["aws:access-control-allow-origin"] == "https://tms.example.com"
    assert claims["exp"] == int(NOW) + 600 and d["expires_at"] == "2026-12-07T01:50:10.000Z"
    assert jwt.get_unverified_header(tok)["alg"] == "ES384"
    client.get("/api/smoke-live/playback-token", headers=member())
    assert aws.ssm.calls == 1  # 비밀키는 처음 한 번만 읽음


# ── 설정 없음 ────────────────────────────────────────────────────────


def test_missing_settings_are_503(aws, monkeypatch):
    monkeypatch.delenv("SMOKE_LIVE_BUCKET")
    r = client.get("/api/smoke-live/status", headers=member())
    assert r.status_code == 503 and r.json()["detail"]["code"] == "not_configured"
    monkeypatch.delenv("SMOKE_LIVE_PLAYBACK_KEY_PARAM")
    r = client.get("/api/smoke-live/playback-token", headers=member())
    assert r.status_code == 503 and "SMOKE_LIVE_PLAYBACK_KEY_PARAM" in r.json()["detail"]["message"]
