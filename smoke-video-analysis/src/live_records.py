'''
- 실시간 분석 결과를 계약 형식의 기록으로 만듦
- 작업자가 쓰고 API, 화면이 읽으므로, 필드 이름, 단위, 반올림 S3 경로를 이 파일 한곳에서 정함
- 시작 t는 모두 epoch 초.
'''
import json
from datetime import datetime, timezone

SCHEMA_VERSION = 1
STATUS_KEY = "status/latest.json"

def iso(t):
    '''
        epoch 초 -> "2026-12-07T01:33:53.277Z". None이면 None
    '''
    if t is None:
        return None
    ms = round(t * 1000)
    dt = datetime.fromtimestamp(ms // 1000, timezone.utc)
    return f"{dt:%Y-%m-%dT%H:%M:%S}.{ms % 1000:03d}Z"

def _r(x, n):
    '''
        소수 n자리 반올림. None은 그대로
    '''
    return None if x is None else round(float(x), n)

# ----------- ID와 S3 경로 ------------

def make_run_id(worker, t):
    '''
        실행 ID = 작업자 이름-시작 UTC
    '''
    return f"{worker}-{datetime.fromtimestamp(t, timezone.utc):%Y%m%dT%H%M%SZ}"

def event_id(run_id, n):
    return f"{run_id}#{n}"

def event_file(eid):
    '''
        파일 이름에는 #을 쓰지 않음
    '''
    return eid.replace("#", "_")

def run_key(run_id):
    return f"runs/{run_id}/run.json"

def series_key(run_id, t):
    '''
        분 단위 시계열 파일: 그 분의 줄을 모두 담음
    '''
    return f"runs/{run_id}/series/{datetime.fromtimestamp(t, timezone.utc):%Y%m%dT%H%M}.jsonl"

def event_key(eid):
    return f"events/{event_file(eid)}.json"

def snapshot_key(eid):
    return f"snapshots/{event_file(eid)}.jpg"

def alert_key(eid):
    '''
        경고 기록 경로. 경고마다 한 번만 씀
    '''
    return f"alerts/{event_file(eid)}.json"

def alert_snapshot_key(eid):
    '''
        경고 순간 사진. 확정 사진과 같은 snapshots/아래라 30일 뒤 지워짐
    '''
    return f"snapshots/{event_file(eid)}_alert.jpg"

# --------- 기록 ----------

def run_record(run_id, started, worker, source, model, rules, video):
    '''
        작업자를 켤 때 한 번. source는 카메라 이름
    '''
    return {"schema_version": SCHEMA_VERSION, "type": "run", "run_id": run_id, "started_at": iso(started), 
            "worker": worker, "source": source, "model": dict(model), "rules": dict(rules), "video": dict(video)}

def event_confirmed(run_id, n, info, time_source, model, rules, snapshot = True):
    '''
        analyze_iter의 ("confirmed", n, info) -> 확정 순간 이벤트 기록
    '''
    eid = event_id(run_id, n)
    return {"schema_version": SCHEMA_VERSION, "type": "event", "state": "confirmed",
            "event_id": eid, "run_id": run_id,
            "start_at": iso(info["start"]), "confirmed_at": iso(info["t"]),
            "area_at_confirm": _r(info["area"], 2), "n_masks_at_confirm": info["n_boxes"],
            "conf_max_at_confirm": _r(info["conf_max"], 3),
            "snapshot": snapshot_key(eid) if snapshot else None,
            "time_source": time_source,
            "model": {"name": model["name"], "conf": model["conf"]},
            "rules": {"fps": rules["fps"], "n_on": rules["n_on"], "m_off": rules["m_off"]}}

ENDED_BY = {"video_end": "stopped"}

def event_ended(confirmed, ev):
    '''
        확정 기록 + analyze_iter의 ("ended, n, Event) -> 종료 기록
    '''
    d = ev.to_dict() if hasattr(ev, "to_dict") else dict(ev)
    return {**confirmed, "state": "ended",
            "end_at": iso(d["end"]), "duration_s": _r(d["duration"], 1),
            "max_area": _r(d["max_area"], 2), "mean_area": _r(d["mean_area"], 2),
            "area_integral": _r(d["area_integral"], 2), "peak_at": iso(d["peak_time"]),
            "growth_rate": _r(d["growth_rate"], 2),
            "ended_by": ENDED_BY.get(d["ended_by"], d["ended_by"])}

def alert_record(run_id, n, camera, source, start, t, max_area, conf_max, suppressed, time_source, model, rule, snapshot = True):
    '''
        경고 판정 -> 경고 기록
        start: 이벤트 시작, t: 조건을 넘은 프레임 시각
        suppressed: 직전 경고 이후 쿨다운으로 보내지 않은 경고 수
    '''
    eid = event_id(run_id, n)
    return {"schema_version": SCHEMA_VERSION,
            "type": "alert",
            "alert_id": eid,
            "event_id": eid,
            "run_id": run_id,
            "camera": camera,
            "source": source,
            "start_at": iso(start),
            "alert_at": iso(t),
            "duration_s": _r(t - start, 1),
            "max_area": _r(max_area, 2), 
            "conf_max": _r(conf_max, 3),
            "snapshot": alert_snapshot_key(eid) if snapshot else None,
            "suppressed_since_last": int(suppressed), 
            "time_source": time_source,
            "model": {"name": model["name"], "conf": model["conf"]},
            "rule": dict(rule)}

def simplify_polys(polys, max_bytes):
    '''
        마스크 외곽선을 JSON으로 max_bytes 이하가 될 때까지 점을 건너뛰며 줄임
    '''
    polys = [[[round(float(x), 4), round(float(y), 4)] for x, y in p] for p in polys]
    step = 1
    while True:
        out = [p[::step] for p in polys if len(p[::step]) >= 3]
        if not out or len(json.dumps(out, separators = (",", ":"))) <= max_bytes:
            return out
        step *= 2

def series_line(row, eid, max_bytes = 4096):
    '''
         analyze_iter의 ("frame", n, row) -> 시계열 한 줄 (JSON 한 줄이 max_bytes 이하)
    '''
    line = {"at": iso(row["t"]), "area": _r(row["area"], 2), "n": row["n_boxes"],
            "conf_max": _r(row["conf_max"], 3), "active": bool(row["active"]), "event_id": eid,
            "boxes": [[_r(v, 4) for v in b[:4]] for b in row["boxes"]], "polys": []}
    budget = max_bytes - len(dumps_line(line))
    line["polys"] = simplify_polys(row["polys"], budget)
    return line

def dumps_line(obj):
    '''
        JSONL 한 줄 
    '''
    return json.dumps(obj, ensure_ascii = False, separators = (",", ":"))

def heartbeat(run_id, now, last_frame_t, time_source, area, active, eid, broadcasting, model_name):
    '''
        5초마다 status/latest.json에 덮어씀
    '''
    lag = None if last_frame_t is None else _r(now - last_frame_t, 1)
    return  {"schema_version": SCHEMA_VERSION, "type": "heartbeat", "run_id": run_id,
            "at": iso(now), "last_frame_at": iso(last_frame_t), "lag_seconds": lag,
            "time_source": time_source, "area": _r(area, 2), "active": bool(active),
            "event_id": eid if active else None, "broadcasting": bool(broadcasting),
            "model_name": model_name}