import json

from src.live_records import STATUS_KEY, make_run_id
from src.live_worker import LiveSession, UploadPump, control_tick, local_put
from src.stream_control import new_state
from src.uploader import Uploader

T0 = 1_765_100_000.0
RUN = make_run_id("lab-pc", T0)
MODEL = {"name": "S07", "conf": 0.15}
RULES = {"fps": 2, "n_on": 3, "m_off": 4}
CTL = {"poll_seconds": 10, "viewer_fresh_seconds": 90, "linger_seconds": 180, "max_broadcast_seconds": 14400}

def row(t, area, active):
    '''analyze_iter의 frame 기록 모양'''
    return {"t": t, "area": area, "n_boxes": 1 if area else 0, "conf_max": 0.5 if area else None, "active": active,
            "boxes": [(0.5, 0.5, 0.2, 0.1)] if area else [], "polys": [[(0.4, 0.4), (0.6, 0.4), (0.5, 0.6)]] if area else []}

ENDED = {"end": T0 + 5, "duration": 4.0, "max_area": 1.2, "mean_area": 0.8, "area_integral": 3.0,
         "peak_time": T0 + 2, "growth_rate": 0.1, "ended_by": "video_end"}

class FakeSend:
    '''UploadPump 자리: 올린 것을 모음'''
    def __init__(self):
        self.json = []
    def put_json(self, key, obj):
        self.json.append((key, obj))

def session(snaps = None):
    send = FakeSend()
    snap = (lambda eid, result, key = None: snaps.append((eid, result))) if snaps is not None else None
    s = LiveSession(RUN, MODEL, RULES, send, time_source = lambda: "stream", snapshot = snap, log = lambda m: None)
    return s, send

ALERT = {"enabled": True, "min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 0}
CONFIRM = {"t": T0 + 1, "start": T0, "area": 0.8, "n_boxes": 1, "conf_max": 0.5}

def session_alert(snaps = None, alert = ALERT):
    '''
        경고를 켠 세션. 사진은 (eid, key)로 모음
    '''
    send = FakeSend()
    snap = (lambda eid, result, key = None: snaps.append((eid, key))) if snaps is not None else None
    s = LiveSession(RUN, MODEL, RULES, send, time_source = lambda: "stream", snapshot = snap, log = lambda m: None,
                    alert = alert, camera = "kooks2", source = "Tata - Kooksfabriek 2")
    return s, send

def run_event(s, area = 2.0, until = 12.0):
    '''
        확정 -> 0.5초마다 frame (T0 + 1 ~ T0 + until) -> 종료
    '''
    s.handle("confirmed", 1, CONFIRM)
    t = 1.0
    while t <= until + 1e-9:
        s.handle("frame", 1, row(T0 + t, area, True))
        t += 0.5
    s.handle("ended", 1, ENDED)

def uploaded(send, folder):
    return [(k, r) for k, r in send.json if k.startswith(folder)]

# 10초·1%를 넘는 순간 경고 기록을 한 번 올리고, 그 프레임 결과로 경고 사진을 찍음
def test_alert_once():
    snaps = []
    s, send = session_alert(snaps)
    run_event(s)
    alerts = uploaded(send, "alerts/")
    assert len(alerts) == 1
    key, rec = alerts[0]
    assert key == f"alerts/{RUN}_1.json"
    assert rec["type"] == "alert" and rec["camera"] == "kooks2" and rec["source"] == "Tata - Kooksfabriek 2"
    assert rec["duration_s"] == 10.0 and rec["max_area"] == 2.0 and rec["suppressed_since_last"] == 0
    assert rec["snapshot"] == f"snapshots/{RUN}_1_alert.jpg" and rec["time_source"] == "stream"
    assert rec["rule"] == {"min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 0}   # enabled는 기록에 넣지 않음
    assert snaps == [(f"{RUN}#1", None), (f"{RUN}#1", f"snapshots/{RUN}_1_alert.jpg")]          # 확정 사진, 경고 사진

# 짧은 연기(9.5초까지)는 경고 없음, 확정 사진만
def test_alert_too_short():
    snaps = []
    s, send = session_alert(snaps)
    run_event(s, until = 9.5)
    assert uploaded(send, "alerts/") == [] and len(snaps) == 1

# 경고를 꺼도(기본) 화면용 events/ 기록은 경고를 켠 것과 똑같음 (spec FR-003)
def test_alert_off_events_same():
    s_on, send_on = session_alert([])
    run_event(s_on)
    s_off, send_off = session([])
    run_event(s_off)
    assert uploaded(send_off, "alerts/") == []
    assert uploaded(send_on, "events/") == uploaded(send_off, "events/")

# enabled = false면 다른 값이 있어도 경고 없음
def test_alert_disabled_flag():
    s, send = session_alert([], alert = {**ALERT, "enabled": False})
    run_event(s)
    assert uploaded(send, "alerts/") == []

# 사진 함수가 없으면 경고 기록의 snapshot이 None
def test_alert_no_snapshot():
    s, send = session_alert(None)
    run_event(s)
    (_, rec), = uploaded(send, "alerts/")
    assert rec["snapshot"] is None

def run_event_at(s, n, t0, until = 12.0):
    '''
        이벤트 번호 n을 t0에 시작해 0.5초마다 frame (면적 2%) -> 종료
    '''
    s.handle("confirmed", n, {"t": t0 + 1, "start": t0, "area": 2.0, "n_boxes": 1, "conf_max": 0.5})
    t = 1.0
    while t <= until + 1e-9:
        s.handle("frame", n, row(t0 + t, 2.0, True))
        t += 0.5
    s.handle("ended", n, {**ENDED, "end": t0 + until})

# 쿨다운 10분: 쿨다운 안의 경고는 올리지 않고 로그만, 쿨다운 뒤 기록에 추가 건수가 실림
def test_alert_cooldown_in_worker():
    logs = []
    send = FakeSend()
    s = LiveSession(RUN, MODEL, RULES, send, time_source = lambda: "stream", log = logs.append,
                    alert = {**ALERT, "cooldown_min": 10}, camera = "kooks2", source = "k2")
    run_event_at(s, 1, T0)                                  # 보냄
    run_event_at(s, 2, T0 + 100)                            # 쿨다운 안: 셈
    run_event_at(s, 3, T0 + 700)                            # 쿨다운 밖: 보냄, 추가 1건
    alerts = uploaded(send, "alerts/")
    assert [k for k, _ in alerts] == [f"alerts/{RUN}_1.json", f"alerts/{RUN}_3.json"]
    assert [r["suppressed_since_last"] for _, r in alerts] == [0, 1]
    skipped = [m for m in logs if m.startswith("[경고-생략]")]
    assert len(skipped) == 1 and f"{RUN}#2" in skipped[0] and "누적 1건" in skipped[0]

# 확정: 이벤트 파일을 바로 올리고, 바로 뒤 frame 결과(마스크)로 사진을 찍음. 종료: 같은 파일을 덮어씀
def test_event_confirm_snapshot_end():
    snaps = []
    s, send = session(snaps)
    s.handle("confirmed", 1, {"t": T0 + 1, "start": T0, "area": 0.8, "n_boxes": 1, "conf_max": 0.5})
    key, rec = send.json[0]
    assert key == f"events/{RUN}_1.json" and rec["state"] == "confirmed" and rec["time_source"] == "stream"
    assert rec["snapshot"] == f"snapshots/{RUN}_1.jpg" and snaps == []
    s.handle("frame", 1, row(T0 + 1, 0.8, True))
    assert snaps[0][0] == f"{RUN}#1" and snaps[0][1]["polys"]          # 사진은 마스크가 있는 결과로
    s.handle("frame", 1, row(T0 + 1.5, 0.9, True))
    assert len(snaps) == 1                                                # 사진은 한 번만
    s.handle("ended", 1, ENDED)
    key2, rec2 = send.json[1]
    assert key2 == key and rec2["state"] == "ended" and rec2["ended_by"] == "stopped"

# 사진 함수가 없으면 이벤트 기록의 snapshot이 None
def test_no_snapshot():
    s, send = session(None)
    s.handle("confirmed", 1, {"t": T0 + 1, "start": T0, "area": 0.8, "n_boxes": 1, "conf_max": 0.5})
    s.handle("frame", 1, row(T0 + 1, 0.8, True))
    assert send.json[0][1]["snapshot"] is None

# frame: 그리기용 최신 결과, 시계열 줄(진행 중 이벤트 ID), heartbeat 상태가 바뀜
def test_frame_updates_latest_series_heartbeat():
    s, _ = session()
    assert s.latest() is None and s.heartbeat_record(T0, False)["last_frame_at"] is None
    s.handle("confirmed", 1, {"t": T0 + 1, "start": T0, "area": 0.8, "n_boxes": 1, "conf_max": 0.5})
    s.handle("frame", 1, row(T0 + 1, 0.8, True))
    assert s.latest()["t"] == T0 + 1 and s.latest()["active"] is True
    (key, body), = s.take_series()
    line = json.loads(body.decode("utf-8").splitlines()[0])
    assert key.startswith(f"runs/{RUN}/series/") and line["event_id"] == f"{RUN}#1" and line["n"] == 1
    hb = s.heartbeat_record(T0 + 31, True)
    assert hb["active"] and hb["event_id"] == f"{RUN}#1" and hb["lag_seconds"] == 30.0 and hb["broadcasting"]
    s.handle("frame", None, row(T0 + 1.5, 0.0, False))
    hb = s.heartbeat_record(T0 + 32, False)
    assert hb["active"] is False and hb["event_id"] is None and hb["time_source"] == "stream"

class Clock:
    def __init__(self, t):
        self.t = t
    def __call__(self):
        return self.t

# 업로드 펌프: 넣은 것은 다음 틱에 바로, 시계열 1초, heartbeat 5초마다. 실패분은 대기열 -> 다음 재전송에 올라감
def test_upload_pump(tmp_path):
    sent, down = {}, [False]
    def put(key, data, content_type):
        if down[0]:
            raise OSError("network")
        sent[key] = (data, content_type)
    clock = Clock(T0)
    up = Uploader(put, tmp_path, now = clock, prefix = "smoke-live/")
    pump = UploadPump(up, now = clock)
    s = LiveSession(RUN, MODEL, RULES, pump, log = lambda m: None)
    pump.put_json("runs/x/run.json", {"type": "run"})
    s.handle("frame", None, row(T0, 0.0, False))
    pump.tick(s, lambda: False)
    assert "smoke-live/runs/x/run.json" in sent and f"smoke-live/{STATUS_KEY}" in sent
    assert any("/series/" in k and ct == "application/x-ndjson" for k, (_, ct) in sent.items())
    sent.clear()
    clock.t += 2
    pump.tick(s, lambda: False)
    assert f"smoke-live/{STATUS_KEY}" not in sent                        # heartbeat는 5초마다
    down[0] = True                                                        # 네트워크 끊김
    pump.put_json("events/e.json", {"state": "confirmed"})
    clock.t += 4
    pump.tick(s, lambda: True)
    assert sorted(up.pending()) == ["events/e.json", STATUS_KEY]
    down[0] = False                                                       # 복구
    clock.t += 10
    pump.tick(s, lambda: True)
    assert up.pending() == [] and "smoke-live/events/e.json" in sent

# 제어: 신호가 있으면 켜고, 확인 실패는 상태 유지로 넘기고 로그에 오류 종류만
def test_control_tick():
    logs, calls = [], []
    st = control_tick(new_state(), lambda: [T0 - 10], T0, CTL, calls.append, logs.append)
    assert st["on"] and calls == [True] and "켬" in logs[-1]
    def broken():
        raise RuntimeError("s3://secret-path")
    st = control_tick(st, broken, T0 + 10, CTL, calls.append, logs.append)
    assert st["on"] and calls == [True, True]
    assert "RuntimeError" in logs[-1] and "secret-path" not in logs[-1]

# --no-upload: S3 경로 그대로 로컬 파일로 덮어씀
def test_local_put(tmp_path):
    put = local_put(tmp_path)
    put("smoke-live/events/a.json", b"1", "application/json")
    put("smoke-live/events/a.json", b"2", "application/json")
    assert (tmp_path / "smoke-live" / "events" / "a.json").read_bytes() == b"2"
    assert not list(tmp_path.rglob("*.tmp"))

# 경고 사진은 연기가 보이는 프레임 결과로 찍음 (마스크가 빈 프레임으로 찍지 않음)
def test_alert_photo_has_mask():
    shots = []
    send = FakeSend()
    s = LiveSession(RUN, MODEL, RULES, send, time_source = lambda: "stream", log = lambda m: None,
                    snapshot = lambda eid, result, key = None: shots.append((key, result["t"], len(result["polys"]))),
                    alert = ALERT, camera = "kooks2", source = "k2")
    s.handle("confirmed", 1, CONFIRM)
    t = 1.0
    while t <= 9.5 + 1e-9:                                   # 9.5초까지 연기 보임
        s.handle("frame", 1, row(T0 + t, 2.0, True))
        t += 0.5
    s.handle("frame", 1, {**row(T0 + 10.0, 0.0, True), "boxes": [], "polys": [], "conf_max": None})   # 10초: 끊김
    s.handle("frame", 1, row(T0 + 10.5, 2.0, True))           # 10.5초: 다시 보임
    alert_shots = [x for x in shots if x[0]]
    assert alert_shots == [(f"snapshots/{RUN}_1_alert.jpg", T0 + 10.5, len(row(T0, 2.0, True)["polys"]))]