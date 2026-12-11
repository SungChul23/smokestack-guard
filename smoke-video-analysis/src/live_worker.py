'''
- 실시간 작업자의 조립 부품
'''
import os
import queue
import threading
from pathlib import Path

from src.live_alert import AlertGate
from src.live_records import STATUS_KEY, alert_key, alert_record, dumps_line, event_confirmed, event_ended, event_key, heartbeat, series_line
from src.stream_control import decide
from src.uploader import SeriesBuffer

class LiveSession:
    '''
        분석 스레드가 handle로 기록을 넣고, 그리기, 업로드 스레드가 latest, take_series, heartbeat_record로 꺼냄
    '''
    def __init__(self, run_id, model, rules, send, time_source = lambda: "receive", snapshot = None, log = print,
                 alert = None, camera = "", source = ""):
        self.run_id, self.model, self.rules, self.send = run_id, model, rules, send
        self.time_source, self.snapshot, self.log = time_source, snapshot, log
        self.series = SeriesBuffer(run_id, max_lines = int(rules["fps"] * 60))                      # 2fps면 1분에 120줄
        self.lock = threading.Lock()                                                                    # 스레드 사이에 나누는 값 보호
        self.confirmed = {}                                                                                 # 진행 중 이벤트: 번호 -> 확정 기록
        self.result = None                                                                                        # 그리기용 마지막 분석 결과
        self.last = {"t": None, "area": None, "active": False, "eid": None}                       # heartbeat용 마지막 상태
        self.pending_snap = None                                                                                  # 다음 프레임 결과로 사진을 찍을 이벤트
        self.camera, self.source = camera, source
        self.alert_rule, self.gate = None, None
        if alert and alert.get("enabled"):
            self.alert_rule = {k: alert[k] for k in ("min_duration_s", "min_max_area_pct", "cooldown_min")}
            self.gate = AlertGate(**self.alert_rule)

    def handle(self, kind, n, item):
        '''
            analyze_iter의 (종류, 번호, 내용) 하나를 처리
        '''
        if kind == "confirmed":
            rec = event_confirmed(self.run_id, n, item, self.time_source(), self.model, self.rules, snapshot = self.snapshot is not None)
            self.confirmed[n] = rec                                 # 종료 때 이어 쓰려고 보관
            self.send.put_json(event_key(rec["event_id"]), rec)     # 이벤트 파일 바로 올림
            self.pending_snap = rec["event_id"]                # 사진은 바로 뒤 frame과 마스크로
            self.log(f"[경보] {rec['confirmed_at']} 연기 확정 {rec['event_id']}  "
                    f"면적 {rec['area_at_confirm']}%  덩어리 {rec['n_masks_at_confirm']}개")
            if self.gate:
                self.gate.start(n, item["start"], item["area"], item["conf_max"])
        elif kind == "frame":                                                                   # 분석한 프레임 하나
            eid = self.confirmed[n]["event_id"] if n in self.confirmed else None    # 진행 중 이벤트 ID
            result = {"t": item["t"], "active": item["active"], "boxes": item["boxes"], "polys": item["polys"]}
            with self.lock:
                self.result = result                # 그리기 쪽이 다음 프레임 부터 씀
                self.last = {"t": item["t"], "area": item["area"], "active": item["active"], "eid": eid}
                self.series.add(item["t"], series_line(item, eid))  # 분 단위 시계열에 한 줄
            if self.pending_snap and self.snapshot:                 # 확정 직후 프레임이면
                self.snapshot(self.pending_snap, result)            # 마스크를 그린 사진을 올림
            self.pending_snap = None
            if self.gate and n in self.confirmed:
                before = self.gate.suppressed
                hit = self.gate.update(n, item["t"], item["area"], item["conf_max"])
                if hit:
                    self._send_alert(n, hit, result)
                elif self.gate.suppressed > before:
                    self.log(f"[경고-생략] {self.confirmed[n]['event_id']} 쿨다운 중 (누적 {self.gate.suppressed}건, "
                            f"다음 경고 메일에 함께 알림)")
        elif kind == "ended":
            confirmed =self.confirmed.pop(n, None)
            if self.gate:
                self.gate.end(n)
            if confirmed is None:
                return
            rec = event_ended(confirmed, item)
            self.send.put_json(event_key(rec["event_id"]), rec)
            self.log(f"[종료] {rec['end_at']} {rec['event_id']} 끝  지속 {rec['duration_s']}초  "
                     f"최대 {rec['max_area']}%  ({rec['ended_by']})")

    def _send_alert(self, n, hit, result):
        '''
            경고 판정 -> 경고 사진 + 경고 기록 한 번 올림
        '''
        rec = alert_record(self.run_id, n, self.camera, self.source, hit["start"], hit["t"], hit["max_area"], hit["conf_max"], 
                           hit["suppressed"], self.time_source(), self.model, self.alert_rule, snapshot = self.snapshot is not None)
        if self.snapshot:
            self.snapshot(rec["event_id"], result, key = rec["snapshot"])
        self.send.put_json(alert_key(rec["event_id"]), rec)
        self.log(f"[경고] {rec['alert_at']} {rec['event_id']}  지속 {rec['duration_s']}초  "
                 f"최대 {rec['max_area']}%  (지난 경고 이후 추가 {rec['suppressed_since_last']}건)")

    def latest(self):
        '''
            그리기용 마지막 분석 결과
        '''
        with self.lock:
            return self.result

    def take_series(self):
        '''
            바뀐 분 단위 시계열 파일
        '''
        with self.lock:
            return self.series.take()

    def heartbeat_record(self, now, broadcasting):
        '''
            status/latest.json에 쓸 heartbeat
        '''
        with self.lock:
            s = dict(self.last)
        return heartbeat(self.run_id, now, s["t"], self.time_source(), s["area"], s["active"], s["eid"], broadcasting, self.model["name"])

class UploadPump:
    '''
        업로드 전용 스레드에서 tick을 부름.
        다른 스레드는 put_json, put_bytes로 넣기만 함
    '''
    def __init__(self, uploader, now, heartbeat_seconds = 5, series_seconds = 1, flush_seconds = 10):
        self.uploader, self.now = uploader, now
        self.every = {"series": series_seconds, "heartbeat": heartbeat_seconds, "flush": flush_seconds}
        self.due = {name: 0.0 for name in self.every}       # 다음에 할 시각
        self.q = queue.Queue()                                         # 올릴 것

    def put_bytes(self, key, data, content_type):
        self.q.put((key, data, content_type))             # 넣기만 하고 바로 돌아감
        return True

    def put_json(self, key, obj):
        return self.put_bytes(key, dumps_line(obj).encode("utf-8"), "application/json")

    def tick(self, session, broadcasting, force = False):
        '''
            한 번 돌기. broadcasting() -> 지금 송출 중인지. force면 추가와 상관 없이 모두
        '''
        while True:
            try:
                key, data, content_type = self.q.get_nowait()
            except queue.Empty:
                break
            self.uploader.put_bytes(key, data, content_type)
        now = self.now()
        if force or now >= self.due["series"]:
            for key, body in session.take_series():
                self.uploader.put_bytes(key, body, "application/x-ndjson")
            self.due["series"] = now + self.every["series"]
        if force or now >= self.due["heartbeat"]:
            self.uploader.put_json(STATUS_KEY, session.heartbeat_record(now, broadcasting()))
            self.due["heartbeat"] = now + self.every["heartbeat"]
        if force or now >= self.due["flush"]:
            self.uploader.flush_spool()
            self.due["flush"] = now + self.every["flush"]

    def run(self, session, broadcasting, stop, sleep, period = 0.2):
        '''
            stop이 참이 될 때까지 period초마다 tick
        '''
        while not stop():
            self.tick(session, broadcasting)
            sleep(period)

def control_tick(state, read, now, cfg, ensure, log = print):
    '''
        제어 스레드 한 번: read() -> 신호 시각 목록, ensure(on) -> 송출 켜기, 끄기
    '''
    try:    
        times = read()                                                  # s3 시청 신호 읽기
    except Exception as e:                                                   # 확인 실패는 decide에 None으로
        log(f"[제어] 시청 신호 확인 실패: {type(e).__name__}")                # 오직 종류만
        times = None
    state, action, why = decide(state, times, now, cfg)
    if action:
        log(f"[제어] 송출 {'켬' if action == 'start' else '끔'} ({why})")
    ensure(state["on"])
    return state

def local_put(root):
    '''
        --no-upload용 put: root/<s3 경로>dp vkdlffh TMa
    '''
    root = Path(root)
    def put(key, data, content_type):
        path = root / key
        path.parent.mkdir(parents = True, exist_ok = True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return put