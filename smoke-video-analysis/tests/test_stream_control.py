import pytest
import sys
from types import SimpleNamespace
from src.stream_control import decide, iso_to_epoch, new_state, read_viewers, s3_viewer_io

CFG = {"poll_seconds": 10, "viewer_fresh_seconds": 90, "linger_seconds": 180, "max_broadcast_seconds": 14400}
T = 1_765_100_000.0

def on_state(since = T, last = T):
    return {"on": True, "on_since": since, "last_signal": last, "fail_since": None}

# 꺼져 있고 90초 안 신호가 있으면 켬
def test_start_on_fresh_signal():
    s, action, why = decide(new_state(), [T - 30], T, CFG)
    assert action == "start" and why == "viewer" and s["on"] and s["on_since"] == T and s["last_signal"] == T - 30

# 신호가 없거나 90초보다 오래된 신호뿐이면 계속 꺼짐
def test_stay_off():
    assert decide(new_state(), [], T, CFG)[1] is None
    s, action, _ = decide(new_state(), [T - 91], T, CFG)
    assert action is None and not s["on"]

# 켜져 있으면 마지막 신호 뒤 180초까지 유지, 넘으면 끔
def test_linger_then_stop():
    s, action, _ = decide(on_state(last = T), [T], T + 179, CFG)
    assert action is None and s["on"]
    s, action, why = decide(on_state(last = T), [T], T + 181, CFG)
    assert action == "stop" and why == "no_viewer" and not s["on"] and s["on_since"] is None

# 새 신호가 오면 마지막 신호 시각이 늘어나 계속 유지
def test_new_signal_extends():
    s, _, _ = decide(on_state(last = T), [T + 170], T + 175, CFG)
    s, action, _ = decide(s, [T + 170], T + 300, CFG)
    assert action is None and s["on"] and s["last_signal"] == T + 170

# 4시간 넘으면 신호가 있어도 끄고, 다음 확인에 신호가 있으면 다시 켬
def test_max_duration_restart():
    s, action, why = decide(on_state(since = T, last = T + 14390), [T + 14390], T + 14400, CFG)
    assert action == "stop" and why == "max_duration"
    s, action, _ = decide(s, [T + 14400], T + 14410, CFG)
    assert action == "start" and s["on_since"] == T + 14410

# 신호 확인 실패: 그대로 두다가 180초 넘게 이어지면 끔. 성공하면 실패 기록이 지워짐
def test_check_failure():
    s, action, _ = decide(on_state(last = T), None, T + 10, CFG)
    assert action is None and s["on"] and s["fail_since"] == T + 10
    s, action, _ = decide(s, None, T + 150, CFG)
    assert action is None and s["fail_since"] == T + 10
    s2, action, why = decide(s, None, T + 191, CFG)
    assert action == "stop" and why == "check_failed"
    s3, _, _ = decide(s, [T + 150], T + 160, CFG)
    assert s3["fail_since"] is None and s3["on"]
    off, action, _ = decide(new_state(), None, T, CFG)
    assert action is None and not off["on"]                             # 꺼져 있으면 실패해도 그대로

# S3 신호 읽기: 서버 시각(at)을 읽고, 오래 전에 수정된 파일과 망가진 파일은 건너뜀
def test_read_viewers():
    files = {"v/a.json": {"view_session_id": "a", "at": "2026-12-07T01:40:00.120Z"},
             "v/b.json": {"view_session_id": "b"},
             "v/c.json": {"view_session_id": "c", "at": "2026-12-06T01:40:00.000Z"}}
    at_a = iso_to_epoch("2026-12-07T01:40:00.120Z")
    listing = [("v/a.json", at_a), ("v/b.json", at_a), ("v/c.json", at_a - 86400)]
    read = []
    def get_json(key):
        read.append(key)
        return files[key]
    times = read_viewers(lambda: listing, get_json, now = at_a + 5, within = 180)
    assert times == [pytest.approx(at_a)]
    assert "v/c.json" not in read                                        # 오래된 파일은 읽지도 않음

# 시청 신호는 그 카메라 접두어 아래 control/viewers/에서만 읽음
def test_viewer_folder_has_camera_prefix(monkeypatch):
    asked = []
    pages = SimpleNamespace(paginate = lambda Bucket, Prefix: asked.append(Prefix) or [{"Contents": []}])
    client = SimpleNamespace(get_paginator = lambda name: pages)
    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session = lambda profile_name: SimpleNamespace(client = lambda name: client)))
    list_keys, _ = s3_viewer_io("smoke-worker", "bucekt", "smoke-live/kooks2/")
    assert list_keys() == [] and asked == ["smoke-live/kooks2/control/viewers/"]