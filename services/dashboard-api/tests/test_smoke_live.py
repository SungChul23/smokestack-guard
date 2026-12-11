"""실시간 연기 분석 시연 라우트 (spec 105 T032·T037). S3·SSM은 가짜 객체로 대신한다."""

import json
from datetime import UTC, datetime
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
ARN2 = "arn:aws:ivs:ap-northeast-2:952900391026:channel/test2"
PLAY2 = "https://abc.us-west-2.playback.live-video.net/api/video/v1/test2.m3u8"
CAMERAS = {
    "kooks1": {"name": "Tata - Kooksfabriek 1", "channel_arn": ARN, "playback_url": PLAY},
    "kooks2": {"name": "Tata - Kooksfabriek 2", "channel_arn": ARN2, "playback_url": PLAY2},
}
P = "smoke-live/kooks1/"  # 첫 카메라의 경로 앞부분
CAM = {"camera": "kooks1"}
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
        self.modified: dict[str, datetime] = {}  # LastModified (기본: 지금)
        self.calls = {"list": 0, "get": 0}
        self.puts: list[dict] = []
        self.signed = 0

    def put(self, key, obj):
        text = obj if isinstance(obj, str) else json.dumps(obj)
        self.objects[key] = text.encode("utf-8")

    def list_objects_v2(self, Bucket, Prefix, **kw):  # noqa: N803  (boto3 인자 이름)
        self.calls["list"] += 1
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        now = datetime.fromtimestamp(NOW, UTC)
        return {"Contents": [
            {"Key": k, "ETag": f'"{hash(self.objects[k])}"',
             "LastModified": self.modified.get(k, now)}
            for k in keys
        ]}

    def get_object(self, Bucket, Key):  # noqa: N803
        self.calls["get"] += 1
        if Key not in self.objects:
            raise NoSuchKey(Key)
        return {"Body": SimpleNamespace(read=lambda: self.objects[Key])}

    def put_object(self, **kw):
        self.puts.append(kw)

    def generate_presigned_url(self, op, Params, ExpiresIn):  # noqa: N803
        self.signed += 1  # 실제 서명 URL처럼 만들 때마다 달라짐
        return f"https://signed.example/{Params['Key']}?exp={ExpiresIn}&n={self.signed}"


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
    smoke_live._urls.clear()
    smoke_live._private_key.cache_clear()
    for k, v in {
        "SMOKE_LIVE_BUCKET": "smokestack-vision-live-952900391026",
        "SMOKE_LIVE_PREFIX": "smoke-live/",
        "SMOKE_LIVE_CAMERAS": json.dumps(CAMERAS),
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


ROUTES = [
    ("get", "/status"),
    ("get", "/events"),
    ("get", "/series"),
    ("post", "/viewer"),
    ("get", "/playback-token"),
]


def call(method, path, camera="kooks1", **kw):
    """
    카메라를 붙여 부름: GET은 ?camera=, POST는 본문에
    """
    url = "/api/smoke-live" + path
    if method == "post":
        return client.post(url, json={"view_session_id": VID, "camera": camera}, **kw)
    return client.get(url, params={"camera": camera}, **kw)


@pytest.mark.parametrize("method,path", [*ROUTES, ("get", "/cameras")])
def test_routes_need_login_and_membership(aws, method, path):
    assert call(method, path).status_code == 401
    r = call(method, path, headers={"Authorization": f"Bearer {token()}"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_member"


# ── 카메라 (T055) ────────────────────────────────────────────────────

# ── 카메라 (T055) ────────────────────────────────────────────────────


def test_cameras_list_in_setting_order(aws):
    d = client.get("/api/smoke-live/cameras", headers=member()).json()
    assert d == {
        "cameras": [
            {"id": "kooks1", "name": "Tata - Kooksfabriek 1"},
            {"id": "kooks2", "name": "Tata - Kooksfabriek 2"},
        ]
    }  # 채널 ARN·재생 주소는 목록에 넣지 않음


@pytest.mark.parametrize("method,path", ROUTES)
@pytest.mark.parametrize("bad", ["hoogovens67", "../kooks1", "KOOKS1"])
def test_unknown_camera_is_404(aws, method, path, bad):
    r = call(method, path, camera=bad, headers=member())
    assert r.status_code == 404 and r.json()["detail"]["code"] == "unknown_camera"
    assert not aws.s3.puts and aws.s3.calls == {"list": 0, "get": 0}  # S3를 건드리지 않음


@pytest.mark.parametrize("path", ["/status", "/events", "/series", "/playback-token"])
def test_camera_is_required(aws, path):
    assert client.get("/api/smoke-live" + path, headers=member()).status_code == 422


def test_cameras_do_not_mix(aws):
    aws.s3.put(P + "status/latest.json", heartbeat())  # kooks1만 작업자가 돎
    d1 = call("get", "/status", headers=member()).json()
    d2 = call("get", "/status", camera="kooks2", headers=member()).json()
    assert d1["camera"] == "kooks1" and d1["paused"] is False
    assert d2 == {"camera": "kooks2", "paused": True, "viewers": 0}
    call("post", "/viewer", camera="kooks2", headers=member())
    assert aws.s3.puts[0]["Key"] == f"smoke-live/kooks2/control/viewers/{VID}.json"


# ── 상태 (T037) ──────────────────────────────────────────────────────


def test_status_paused_rule(aws):
    r = call("get", "/status", headers=member())
    assert r.json() == {"camera": "kooks1", "paused": True, "viewers": 0}
    aws.s3.put(P + "status/latest.json", heartbeat())
    d = call("get", "/status", headers=member()).json()
    assert d["paused"] is False and d["run_id"] == RUN
    aws.s3.put(P + "status/latest.json", heartbeat(at="2026-12-07T01:39:39.000Z"))
    assert call("get", "/status", headers=member()).json()["paused"] is True


# 망가진 상태 파일은 500이 아니라 일시 중지, 빈 목록
@pytest.mark.parametrize("hb", [{"run_id": RUN}, {"at": "어제"}, {"at": None}, []])
def test_broken_hearbeat_is_paused(aws, hb):
    aws.s3.put(P + "status/latest.json", hb)
    d = call("get", "/status", headers=member()).json()
    assert d == {"camera": "kooks1", "paused": True, "viewers": 0}
    if not (isinstance(hb, dict) and "run_id" in hb):
        assert call("get", "/events", headers=member()).json()["events"] == []
        assert call("get", "/series", headers=member()).json()["lines"] == []


def test_status_counts_fresh_viewer_signals_per_camera(aws):
    v = P + "control/viewers/"
    for i, age in enumerate((5, 59, 61, 3600)):  # 60초 안 신호만 센다
        aws.s3.put(f"{v}{i}.json", {"at": "x"})
        aws.s3.modified[f"{v}{i}.json"] = datetime.fromtimestamp(NOW - age, UTC)
    aws.s3.put("smoke-live/kooks2/control/viewers/z.json", {"at": "x"})  # 다른 카메라
    d = call("get", "/status", headers=member()).json()
    assert d["viewers"] == 2 and d["paused"] is True  # 작업자가 멈춰도 보는 사람 수는 준다
    assert call("get", "/status", camera="kooks2", headers=member()).json()["viewers"] == 1
    assert "view_session_id" not in json.dumps(d)


# ── 이벤트 ───────────────────────────────────────────────────────────


def test_events_only_current_run_newest_first(aws):
    aws.s3.put(P + "status/latest.json", heartbeat())
    aws.s3.put(P + f"events/{OLD_RUN}_5.json", event(OLD_RUN, 5))  # 지난 run은 섞지 않음
    for n in (1, 2, 10):
        aws.s3.put(P + f"events/{RUN}_{n}.json", event(RUN, n, snapshot=n != 2))
    url = "/api/smoke-live/events"
    d = client.get(url, params=CAM, headers=member()).json()
    assert d["camera"] == "kooks1" and d["run_id"] == RUN
    assert [e["event_id"] for e in d["events"]] == [f"{RUN}#10", f"{RUN}#2", f"{RUN}#1"]
    assert d["events"][0]["snapshot_url"].startswith(
        f"https://signed.example/{P}snapshots/{RUN}_10.jpg"
    )
    assert "snapshot_url" not in d["events"][1]
    d = client.get(url, params=CAM | {"limit": 2}, headers=member()).json()
    assert [e["event_id"] for e in d["events"]] == [f"{RUN}#10", f"{RUN}#2"]
    r = client.get(url, params=CAM | {"limit": 0}, headers=member())
    assert r.status_code == 422


# 작업자를 켠 적이 없으면 목록을 받지 않고 빈 목록
def test_events_before_any_run_is_empty(aws):
    d = call("get", "/events", headers=member()).json()
    assert d == {"camera": "kooks1", "run_id": None, "events": []}
    assert aws.s3.calls["list"] == 0


def test_events_are_cached_and_only_changed_files_are_read(aws):
    aws.s3.put(P + "status/latest.json", heartbeat())
    for n in (1, 2):
        aws.s3.put(P + f"events/{RUN}_{n}.json", event(RUN, n))
    call("get", "/events", headers=member())
    call("get", "/events", headers=member())
    assert aws.s3.calls == {"list": 1, "get": 4}  # 상태 2번 + 본문 2개 (두 번째는 목록·본문 재사용)
    aws.s3.put(P + f"events/{RUN}_2.json", event(RUN, 2, state="confirmed"))
    smoke_live._lists.clear()
    d = call("get", "/events", headers=member()).json()
    assert aws.s3.calls == {"list": 2, "get": 6}  # 상태 1번 + 바뀐 파일 하나만
    assert d["events"][0]["state"] == "confirmed"


# 경보 사진 서명 URL은 사진마다 5분 동안 같은 값 (브라우저 캐시, 깜박임 방지), 5분 뒤 새로
def test_snapshot_url_reused_for_5_minutes(aws, monkeypatch):
    aws.s3.put(P + "status/latest.json", heartbeat())
    aws.s3.put(P + f"events/{RUN}_1.json", event(RUN, 1))
    first = call("get", "/events", headers=member()).json()["events"][0]["snapshot_url"]
    monkeypatch.setattr(smoke_live, "_now", lambda: NOW + 299)
    assert call("get", "/events", headers=member()).json()["events"][0]["snapshot_url"] == first
    monkeypatch.setattr(smoke_live, "_now", lambda: NOW + 301)
    again = call("get", "/events", headers=member()).json()["events"][0]["snapshot_url"]
    assert again != first and aws.s3.signed == 2


# ── 시계열 ───────────────────────────────────────────────────────────


def test_series_last_minutes_of_current_run_without_shapes(aws):
    aws.s3.put(P + "status/latest.json", heartbeat())
    folder = f"{P}runs/{RUN}/series/"
    aws.s3.put(folder + "20261207T0133.jsonl", line("2026-12-07T01:33:59.000Z") + "\n")
    aws.s3.put(folder + "20261207T0138.jsonl", line("2026-12-07T01:38:30.000Z") + "\n")
    aws.s3.put(
        folder + "20261207T0139.jsonl",
        "\n".join(line(f"2026-12-07T01:39:{s:02d}.000Z") for s in (0, 30)) + "\n",
    )
    url = "/api/smoke-live/series"
    d = client.get(url, params=CAM | {"minutes": 1}, headers=member()).json()
    assert d["camera"] == "kooks1" and d["run_id"] == RUN
    assert [x["at"] for x in d["lines"]] == [
        "2026-12-07T01:38:30.000Z",
        "2026-12-07T01:39:00.000Z",
        "2026-12-07T01:39:30.000Z",
    ]
    assert "polys" not in d["lines"][0] and d["lines"][0]["area"] == 1.0
    full = client.get(url, params=CAM | {"minutes": 1, "shapes": True}, headers=member()).json()
    assert full["lines"][0]["polys"]


def test_series_before_any_run_is_empty(aws):
    d = call("get", "/series", headers=member()).json()
    assert d == {"camera": "kooks1", "run_id": None, "lines": []}


# ── 시청 신호 ────────────────────────────────────────────────────────


def test_viewer_writes_signal_with_server_time(aws):
    r = client.post(
        "/api/smoke-live/viewer",
        json={"view_session_id": VID.upper(), "camera": "kooks1"},
        headers=member(),
    )
    assert r.status_code == 200
    put = aws.s3.puts[0]
    assert put["Key"] == f"{P}control/viewers/{VID}.json"
    assert json.loads(put["Body"]) == {"view_session_id": VID, "at": "2026-12-07T01:40:10.000Z"}
    assert "user-1" not in put["Body"].decode()


@pytest.mark.parametrize("bad", ["not-a-uuid", "../../status/latest", ""])
def test_viewer_rejects_non_uuid(aws, bad):
    body = {"view_session_id": bad, "camera": "kooks1"}
    r = client.post("/api/smoke-live/viewer", json=body, headers=member())
    assert r.status_code == 400 and not aws.s3.puts


# ── 재생 토큰 ────────────────────────────────────────────────────────


def test_playback_token_is_es384_signed(aws):
    d = call("get", "/playback-token", headers=member()).json()
    assert d["url"].startswith(PLAY + "?token=")
    tok = d["url"].split("?token=", 1)[1]
    claims = jwt.decode(
        tok, EC_KEY.public_key(), algorithms=["ES384"], options={"verify_exp": False}
    )
    assert claims["aws:channel-arn"] == ARN
    assert claims["aws:access-control-allow-origin"] == "https://tms.example.com"
    assert claims["exp"] == int(NOW) + 600 and d["expires_at"] == "2026-12-07T01:50:10.000Z"
    assert jwt.get_unverified_header(tok)["alg"] == "ES384"
    call("get", "/playback-token", headers=member())
    assert aws.ssm.calls == 1


# ── 설정 없음 ────────────────────────────────────────────────────────


def test_missing_settings_are_503(aws, monkeypatch):
    monkeypatch.delenv("SMOKE_LIVE_BUCKET")
    r = call("get", "/status", headers=member())
    assert r.status_code == 503 and r.json()["detail"]["code"] == "not_configured"
    monkeypatch.delenv("SMOKE_LIVE_PLAYBACK_KEY_PARAM")
    r = call("get", "/playback-token", headers=member())
    assert r.status_code == 503 and "SMOKE_LIVE_PLAYBACK_KEY_PARAM" in r.json()["detail"]["message"]


def test_playback_token_uses_that_cameras_channel(aws):
    d = call("get", "/playback-token", camera="kooks2", headers=member()).json()
    assert d["camera"] == "kooks2" and d["url"].startswith(PLAY2 + "?token=")
    claims = jwt.decode(
        d["url"].split("?token=", 1)[1],
        EC_KEY.public_key(),
        algorithms=["ES384"],
        options={"verify_exp": False},
    )
    assert claims["aws:channel-arn"] == ARN2


@pytest.mark.parametrize("value", [None, "not json", "[]", '{"kooks1": {"name": "x"}}'])
def test_bad_camera_setting_is_503(aws, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SMOKE_LIVE_CAMERAS")
    else:
        monkeypatch.setenv("SMOKE_LIVE_CAMERAS", value)
    r = client.get("/api/smoke-live/cameras", headers=member())
    assert r.status_code == 503 and r.json()["detail"]["code"] == "not_configured"
