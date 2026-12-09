import json
from datetime import datetime, timezone
from src.uploader import SeriesBuffer, Uploader

T0 = datetime(2026, 12, 7, 1, 33, 53, tzinfo = timezone.utc).timestamp()
RUN = "lab-pc-20261207T013353Z"

class FakeS3:
    '''
        가짜 S3: online이 False면 실패. 같은 키는 덮어씀
    '''
    def __init__(self):
        self.online, self.store, self.calls = True, {}, []

    def put(self, key, body, content_type):
        if not self.online:
            raise ConnectionError("offline")
        self.calls.append(key)
        self.store[key] = (body, content_type)

class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

def make(tmp_path, s3 = None, t = T0):
    s3, clock = s3 or FakeS3(), Clock(t)
    return Uploader(s3.put, tmp_path / "spool", clock, prefix = "smoke-live/"), s3, clock 

# 올리기 성공
def test_put_ok(tmp_path):
    up, s3, _ = make(tmp_path)
    assert up.put_json("status/latest.json", {"a": 1, "이름": "연기"}) is True
    body, ct = s3.store["smoke-live/status/latest.json"]
    assert json.loads(body) == {"a": 1, "이름": "연기"} and ct == "application/json"
    assert up.pending() == []

# 실패
def test_spool_and_flush(tmp_path):
    up, s3, clock = make(tmp_path)
    s3.online = False
    assert up.put_json("events/a_1.json", {"n": 1}) is False
    clock.t += 1
    up.put_bytes("snapshots/a_1.jpg", b"\xff\xd8jpg", "image/jpeg")
    assert up.pending() == ["events/a_1.json", "snapshots/a_1.jpg"]
    assert up.flush_spool() == 0
    s3.online = True
    assert up.flush_spool() == 2
    assert s3.calls == ["smoke-live/events/a_1.json", "smoke-live/snapshots/a_1.jpg"]
    assert s3.store["smoke-live/snapshots/a_1.jpg"] == (b"\xff\xd8jpg", "image/jpeg")
    assert up.pending() == [] and list((tmp_path / "spool").iterdir()) == []

# 같은 경로는 대기열에 하나만
def test_same_key_once(tmp_path):
    up, s3, clock = make(tmp_path)
    s3.online = False
    for i in range(5):
        clock.t += 1
        up.put_json("status/latest.json", {"i": i})
    assert up.pending() == ["status/latest.json"]
    s3.online = True
    up.flush_spool()
    up.put_json("status/latest.json", {"i": 9})
    assert list(s3.store) == ["smoke-live/status/latest.json"]
    assert json.loads(s3.store["smoke-live/status/latest.json"][0]) == {"i": 9}

# 끊긴 동안 확정이 대기열에 있고 종료가 바로 올라가면, 오래된 확정이 종료를 덮지 않음
def test_old_spool_never_overwrites(tmp_path):
    up, s3, _ = make(tmp_path)
    s3.online = False
    up.put_json("events/a_1.json", {"state": "confirmed"})
    s3.online = True
    up.put_json("events/a_1.json", {"state": "ended"})
    assert up.pending() == [] and up.flush_spool() == 0
    assert json.loads(s3.store["smoke-live/events/a_1.json"][0]) == {"state": "ended"}

# 24시간보다 오래된 시계열만 버리고 이벤트, 사진은 남김
def test_old_series_dropped(tmp_path):
    up, s3, clock = make(tmp_path)
    s3.online = False
    up.put_bytes(f"runs/{RUN}/series/20261207T0133.jsonl", b"{}\n", "application/x-ndjson")
    up.put_json("events/a_1.json", {"n": 1})
    up.put_bytes("snapshots/a_1.jpg", b"jpg", "image/jpeg")
    clock.t += 25 * 3600
    s3.online = True
    assert up.flush_spool() == 2
    assert sorted(s3.store) == ["smoke-live/events/a_1.json", "smoke-live/snapshots/a_1.jpg"]
    assert up.pending() == []

# 작업자를 다시 켜도 대기열을 이어서 올림
def test_spool_survives_restart(tmp_path):
    up, s3, _ = make(tmp_path)
    s3.online = False
    up.put_json("events/a_1.json", {"n": 1})
    up2, s3b, _ = make(tmp_path)
    assert up2.pending() == ["events/a_1.json"] and up2.flush_spool() == 1
    assert list(s3b.store) == ["smoke-live/events/a_1.json"]

# 카메라 접두어가 기록, 사진 모두에 붙고, 대기열에서 다시 올릴 때도 붙음
def test_camera_prefix_on_all_keys(tmp_path):
    s3 = FakeS3()
    up = Uploader(s3.put, tmp_path / "spool", Clock(T0), prefix = "smoke-live/kooks2/")
    up.put_json("status/latest.json", {"a": 1})
    s3.online = False
    up.put_json("events/a_1.json", {"n": 1})
    up.put_bytes("snapshots/a_1.jpg", b"jpg", "image/jpeg")
    s3.online = True
    assert up.flush_spool() == 2
    assert s3.calls == ["smoke-live/kooks2/status/latest.json", "smoke-live/kooks2/events/a_1.json",
                        "smoke-live/kooks2/snapshots/a_1.jpg"]

# 시계열 버퍼
def test_series_buffer(tmp_path):
    buf = SeriesBuffer(RUN)
    buf.add(T0, {"at": "a"})
    buf.add(T0 + 0.5, {"at": "b"})
    [(key, body)] = buf.take()
    assert key == f"runs/{RUN}/series/20261207T0133.jsonl"
    assert [json.loads(x) for x in body.decode().splitlines()] == [{"at": "a"}, {"at": "b"}]
    assert buf.take() == []
    buf.add(T0 + 1, {"at": "c"})
    assert len(buf.take()[0][1].decode().splitlines()) == 3

# 분이 바뀌면 새 파일로 넘어감
def test_series_buffer_minute_roll():
    buf = SeriesBuffer(RUN)
    buf.add(T0 + 6.5, {"at": "x"})
    buf.take()
    buf.add(T0 + 6.9, {"at": "y"})
    buf.add(T0 + 7.0, {"at": "z"})
    out = dict(buf.take())
    assert len(out[f"runs/{RUN}/series/20261207T0133.jsonl"].splitlines()) == 2
    assert len(out[f"runs/{RUN}/series/20261207T0134.jsonl"].splitlines()) == 1
    buf.add(T0 + 8, {"at": "w"})
    assert [k for k, _ in buf.take()] == [f"runs/{RUN}/series/20261207T0134.jsonl"]

# 한 파일에 최대 120줄 (2fps x 60초)
def test_series_buffer_max_lines():
    buf = SeriesBuffer(RUN)
    t = datetime(2026, 12, 7, 1, 40, tzinfo = timezone.utc).timestamp()
    added = [buf.add(t + i * 0.25, {"i": i}) for i in range(200)]
    assert added.count(True) == 120 and added[120] is False
    assert len(buf.take()[0][1].splitlines()) == 120