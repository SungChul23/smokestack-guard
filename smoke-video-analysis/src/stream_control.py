'''
- 누군가 시연 페이지를 보고 있을 때만 IVS로 송출
    - 페이지가 30초바다 시청 신호를 보내고, API가 S3 control/viewers/<id>.json에 시각(at)을 씀
    - 작업자는 10초마다 신호를 읽어 decide로 켜기, 끄기를 정함
- decide는 순수 함수
- 규칙: 90초 안 신호가 있으면 켬, 마지막 신호 뒤 180초면 끔, 한 번에 4시간 넘으면 끔(신호가 있으면 다음에 다시 켬)
'''
from datetime import datetime

def new_state():
    '''
        처음 상태: 송출 꺼짐
    '''
    return {"on": False, "on_since": None, "last_signal": None, "fail_since": None}

def decide(state, viewer_times, now, cfg):
    '''
        state: 지금 상태, viewer_times: 신호 시각 목록, 확인 실패면 None
    '''
    s = dict(state)                                         # 원래 상태는 바꾸지 않음
    if viewer_times is None:                                # 신호 확인 실패 (S3 오류 등)
        s["fail_since"] = s["fail_since"] if s["fail_since"] is not None else now  # 실패가 시작된 시각
        if s["on"] and now - s["fail_since"] > cfg["linger_seconds"]:  # 오래 실패하면
            return _stop(s), "stop", "check_failed"         # 비용 안전을 위해 끔
        if s["on"] and now - s["on_since"] >= cfg["max_broadcast_seconds"]:  # 4시간 상한은 그대로
            return _stop(s), "stop", "max_duration"
        return s, None, "check_failed"                      # 그 외에는 지금 상태 유지
    s["fail_since"] = None                                  # 확인 성공이면 실패 기록 지움
    if viewer_times:
        latest = max(viewer_times)                          # 가장 최근 신호
        s["last_signal"] = latest if s["last_signal"] is None else max(s["last_signal"], latest)
    fresh = any(now - t <= cfg["viewer_fresh_seconds"] for t in viewer_times)  # 90초 안 신호가 있는지
    if not s["on"]:                                         # 지금 꺼져 있으면
        if fresh:                                           # 보는 사람이 있으면 켬
            s["on"], s["on_since"] = True, now
            return s, "start", "viewer"
        return s, None, "no_viewer"
    if now - s["on_since"] >= cfg["max_broadcast_seconds"]:  # 켜져 있고 4시간 넘음
        return _stop(s), "stop", "max_duration"
    if s["last_signal"] is None or now - s["last_signal"] > cfg["linger_seconds"]:  # 마지막 신호 뒤 3분
        return _stop(s), "stop", "no_viewer"
    return s, None, "viewer"            

def _stop(s):
    '''
        송출 끔 상태로
    '''
    s["on"], s["on_since"] = False, None
    return s

def iso_to_epoch(text):
    '''
        2026-12-0701:40:00.120Z -> epoch  초
    '''
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()

def read_viewers(list_keys, get_json, now, within):
    '''
        S3 control/viewers/의 신호 시각 목록
        within초보다 오래 전에 수정된 파일은 읽지 않음 (판단에 쓰이지 않으므로 요청 수를 줄임)
        목록을 못 읽으면 예외 (부르는 쪽이 None으로 바꿔 decide에 넘김). 망가진 파일 하나는 건너뜀
    '''
    times = []
    for key, modified in list_keys():
        if now - modified > within:
            continue
        try:
            times.append(iso_to_epoch(get_json(key)["at"]))
        except Exception:
            continue
    return times

def s3_viewer_io(profile, bucket, prefix):
    '''
        실제 s3로 list_keys, get_json을 만듦
    '''
    import json
    import boto3
    s3 = boto3.Session(profile_name = profile).client("s3")
    folder = prefix + "control/viewers/"

    def list_keys():
        out = []
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket = bucket, Prefix = folder):
            for obj in page.get("Contents", []):
                out.append((obj["Key"], obj["LastModified"].timestamp()))
        return out

    def get_json(key):
        return json.loads(s3.get_object(Bucket = bucket, Key = key)["Body"].read())

    return list_keys, get_json