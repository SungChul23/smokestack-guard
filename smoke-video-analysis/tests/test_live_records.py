import json
from datetime import datetime, timezone
import pytest
from src.live_records import alert_key, alert_record, alert_snapshot_key, STATUS_KEY, dumps_line, event_confirmed, event_ended, event_file, event_id, event_key, heartbeat, iso, make_run_id, run_key, run_record, series_key, series_line, simplify_polys, snapshot_key
from src.temporal import Event

T0 = datetime(2026, 12, 7, 1, 33, 53, tzinfo = timezone.utc).timestamp()
RUN = "lab-pc-20261207T013353Z"
MODEL = {"name": "S07", "task": "seg", "weight": "ijmond_seg_s07_neg300/best.pt", "conf": 0.15, "imgsz": 640}
RULES = {"fps": 2, "n_on": 3, "m_off": 4, "thr_on": 0.01, "max_gap": 10}

# 시각 UTC, 밀리초까지, 끝에 Z
def test_iso():
    assert iso(T0) == "2026-12-07T01:33:53.000Z"
    assert iso(T0 + 0.2774) == "2026-12-07T01:33:53.277Z"
    assert iso(T0 + 0.9996) == "2026-12-07T01:33:54.000Z"
    assert iso(None) is None

# ID와 경로: 실행 = 작업자-시작UTC, 이벤트 = 실행#번호, 파일 이름에서는 # 대신 _
def test_ids_and_keys():
    assert make_run_id("lab-pc", T0 + 0.9) == RUN
    eid = event_id(RUN, 3)
    assert eid == RUN + "#3" and event_file(eid) == RUN + "_3"
    assert run_key(RUN) == f"runs/{RUN}/run.json"
    assert event_key(eid) == f"events/{RUN}_3.json"
    assert snapshot_key(eid) == f"snapshots/{RUN}_3.jpg"
    assert series_key(RUN, T0 + 400) == f"runs/{RUN}/series/20261207T0140.jsonl"
    assert STATUS_KEY == "status/latest.json"

# run.json: 계약 예시와 같은 키, 스트림 주소는 넣지 않음
def test_run_record():
    video = {"width": 1280, "height": 720, "fps": 30, "bitrate_kbps": 2500}
    r = run_record(RUN, T0, "lab-pc", "frissewind-kooks1", MODEL, RULES, video)
    assert r == {"schema_version": 1, "type": "run", "run_id": RUN, "started_at": "2026-12-07T01:33:53.000Z", 
                 "worker": "lab-pc", "source": "frissewind-kooks1", "model": MODEL, "rules": RULES, "video": video}

INFO = {"t": T0 + 334.45, "start": T0 + 333.45, "area": 1.7412, "n_boxes": 3, "conf_max": 0.61234}

# 확정 기록: 계약 예시의 키와 반올림
def test_event_confirmed():
    c = event_confirmed(RUN, 3, INFO, "stream", MODEL, RULES)
    assert c == {"schema_version": 1, "type": "event", "state": "confirmed",
                 "event_id": RUN + "#3", "run_id": RUN,
                 "start_at": "2026-12-07T01:39:26.450Z", "confirmed_at": "2026-12-07T01:39:27.450Z",
                 "area_at_confirm": 1.74, "n_masks_at_confirm": 3, "conf_max_at_confirm": 0.612,
                 "snapshot": f"snapshots/{RUN}_3.jpg", "time_source": "stream",
                 "model": {"name": "S07", "conf": 0.15}, "rules": {"fps": 2, "n_on": 3, "m_off": 4}}
    assert event_confirmed(RUN, 3, {**INFO, "conf_max": None}, "receive", MODEL, RULES, snapshot = False)["snapshot"] is None

def make_event(ended_by):
    return Event(start = T0 + 333.45, end = T0 + 342.45, duration = 9.0, confirmed_at = T0 + 334.45, 
                 ended_by = ended_by, max_area = 9.6312, mean_area = 4.1888, area_integral = 33.5649, 
                 peak_time = T0 + 339.45, growth_rate = 1.3249)

# 종료 기록: 확정 필드를 그대로 두고 종료 필드를 더함
def test_event_ended():
    c = event_confirmed(RUN, 3, INFO, "stream", MODEL, RULES)
    e = event_ended(c, make_event("off"))
    assert {k: e[k] for k in c if k != "state"} == {k: c[k] for k in c if k != "state"}
    assert e["state"] == "ended"
    assert {k: e[k] for k in ["end_at", "duration_s", "max_area", "mean_area", "area_integral", "peak_at",
                              "growth_rate", "ended_by"]} == {
        "end_at": "2026-12-07T01:39:35.450Z", "duration_s": 9.0, "max_area": 9.63, "mean_area": 4.19,
        "area_integral": 33.56, "peak_at": "2026-12-07T01:39:32.450Z", "growth_rate": 1.32, "ended_by": "off"}
    assert event_ended(c, make_event("video_end"))["ended_by"] == "stopped"
    assert event_ended(c, make_event("gap").to_dict())["ended_by"] == "gap"
    assert c["state"] == "confirmed" 

ROW = {"t": T0 + 334.45, "area": 1.7412, "n_boxes": 1, "conf_max": 0.61234, "active": True,
       "boxes": [(0.44123, 0.61204, 0.08199, 0.10101)], "polys": [[(0.40001, 0.56), (0.48, 0.56), (0.47, 0.66)]]}

# 시계열 한 줄: 좌표 넷째 자리
def test_series_line():
    s = series_line(ROW, RUN + "#3")
    assert s == {"at": "2026-12-07T01:39:27.450Z", "area": 1.74, "n": 1, "conf_max": 0.612, "active": True,
                 "event_id": RUN + "#3", "boxes": [[0.4412, 0.612, 0.082, 0.101]],
                 "polys": [[[0.4, 0.56], [0.48, 0.56], [0.47, 0.66]]]}
    empty = series_line({**ROW, "area": 0.0, "n_boxes": 0, "conf_max": None, "active": False, "boxes": [], "polys": []}, None)
    assert empty["n"] == 0 and empty["boxes"] == [] and empty["polys"] == [] and empty["event_id"] is None

# 큰 마스크도 JSON 한 줄이 4KB를 넘지 않음
def test_series_line_size_limit():
    big = [[(0.5 + 0.3 * (i % 7) / 7, 0.2 + 0.6 * i / 900) for i in range(900)] for _ in range(3)]
    s = series_line({**ROW, "polys": big}, None)
    assert len(dumps_line(s).encode("utf-8")) <= 4096
    assert s["polys"] and all(len(p) >= 3 for p in s["polys"])

# 점이 3개 미만이 되는 외곽선은 빼고, 아무리 줄여도 크면 빈 목록
def test_simplify_polys():
    tri = [(0.1, 0.1), (0.2, 0.1), (0.2, 0.2)]
    assert simplify_polys([tri, [(0.1, 0.1), (0.2, 0.2)]], 1000) == [[[0.1, 0.1], [0.2, 0.1], [0.2, 0.2]]]
    assert simplify_polys([tri], 5) == []

# heartbeat: 지연 = 작업자 시계 - 마지막 프레임 원본 시각
def test_heartbeat():
    h = heartbeat(RUN, now = T0 + 367.12, last_frame_t = T0 + 335.45, time_source = "stream", area = 2.3456,
                  active = True, eid = RUN + "#3", broadcasting = True, model_name = "S07")
    assert h == {"schema_version": 1, "type": "heartbeat", "run_id": RUN, "at": "2026-12-07T01:40:00.120Z",
                 "last_frame_at": "2026-12-07T01:39:28.450Z", "lag_seconds": 31.7, "time_source": "stream",
                 "area": 2.35, "active": True, "event_id": RUN + "#3", "broadcasting": True, "model_name": "S07"}
    idle = heartbeat(RUN, now = T0 + 5, last_frame_t = None, time_source = "receive", area = 0.0,
                     active = False, eid = RUN + "#3", broadcasting = False, model_name = "S07")
    assert idle["event_id"] is None and idle["last_frame_at"] is None and idle["lag_seconds"] is None

# 모든 기록이 JSON으로 저장됨 (튜플·None 포함)
def test_records_are_json():
    c = event_confirmed(RUN, 1, INFO, "stream", MODEL, RULES)
    for rec in [c, event_ended(c, make_event("off")), series_line(ROW, None)]:
        assert json.loads(dumps_line(rec)) == json.loads(json.dumps(rec))

ALERT_RULE = {"min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}

# 경고 경로: alert/<이벤트 파일>.json 경고 사진은 snapshots/<이벤트 파일>_alert.jpg
def test_alert_keys():
    eid = event_id(RUN, 7)
    assert alert_key(eid) == f"alerts/{RUN}_7.json"
    assert alert_snapshot_key(eid) == f"snapshots/{RUN}_7_alert.jpg"

# 경고 기록: 계약과 같은 키, 반올림
def test_alert_record():
    rec = alert_record(RUN, 7, "kooks2", "Tata - Kooksfabriek 2", T0, T0 + 10.04, 3.4249, 0.61149, 2, "stream", MODEL, ALERT_RULE)
    assert rec == { 
        "schema_version": 1, "type": "alert",
        "alert_id": RUN + "#7", "event_id": RUN + "#7", "run_id": RUN,
        "camera": "kooks2", "source": "Tata - Kooksfabriek 2",
        "start_at": "2026-12-07T01:33:53.000Z", "alert_at": "2026-12-07T01:34:03.040Z",
        "duration_s": 10.0, "max_area": 3.42, "conf_max": 0.611,
        "snapshot": f"snapshots/{RUN}_7_alert.jpg",
        "suppressed_since_last": 2, "time_source": "stream",
        "model": {"name": "S07", "conf": 0.15},                            # 모델은 이름·conf만
        "rule": ALERT_RULE
        }
    json.dumps(rec)

# 사진이 없으면 snapshot은 None, 기준 dict는 복사본
def test_alert_record_no_snapshot():
    rule = dict(ALERT_RULE)
    rec = alert_record(RUN, 1, "kooks1", "k1", T0, T0 + 12, 1.0, 0.5, 0, "receive", MODEL, rule, snapshot = False)
    assert rec["snapshot"] is None and rec["suppressed_since_last"] == 0
    rule["cooldown_min"] = 99
    assert rec["rule"]["cooldown_min"] == 10.0