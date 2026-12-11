'''
- 실시간 연기 분석 작업자 (spec 105 T026·T036)
    - YouTube 라이브 수신 -> S07 2fps 분석 -> 기록을 S3에 올림
    - 모든 프레임에 결과를 그려, 누군가 보고 있을 때만 IVS로 송출
- 스레드: 수신(read_loop, 그리기·송출 포함), 분석(메인), 업로드(UploadPump), 제어(10초마다 시청 신호)
- 비밀값: AWS 키는 프로필에만, 송출 키는 SSM에서 시작 때 한 번 읽어 메모리에만. 영상 주소·키는 출력하지 않음
- Ultralytics를 import하므로 spec 104 T008 전에는 커밋하지 않음
'''
import argparse
import signal
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from analyze_video import make_detector, resolve
from src.broadcaster import Broadcaster, ffmpeg_args, ssm_stream_key, null_args
from src.live_config import ConfigError, load_config, camera_of
from src.live_records import make_run_id, run_key, run_record
from src.live_worker import LiveSession, UploadPump, control_tick, local_put
from src.overlay import draw, layout, upload_snapshot
from src.pacer import Pacer
from src.stream_control import new_state, read_viewers, s3_viewer_io
from src.stream_source import LatestFrame, read_loop, sample_latest
from src.uploader import Uploader, make_s3_put
from src.video_pipeline import analyze_iter
from src.youtube_source import LiveOpener, http_fetch, streamlink_runner, ytdlp_runner

def parse_args():
    ap = argparse.ArgumentParser(description = "실시간 연기 분석 작업자 (spec 105)")
    ap.add_argument("--config", default = "config/live_worker.toml", help = "설정 파일")
    ap.add_argument("--no-upload", action = "store_true", help = "S3 대신 --local-dir에 같은 경로로 씀")
    ap.add_argument("--no-broadcast", action = "store_true", help = "IVS 송출 끔")
    ap.add_argument("--show", action = "store_true", help = "그린 영상을 로컬 창에 띄움 (창에서 q로 멈춤)")
    ap.add_argument("--source", default = None, help = "가짜 입력 영상 파일 (끝나면 처음부터 반복)")
    ap.add_argument("--replay-fps", type = float, default = 30.0, help = "--source 재생 속도")
    ap.add_argument("--device", default = None, help = "GPU 번호 또는 cpu. 없으면 GPU가 있으면 0")
    ap.add_argument("--duration", type = float, default = 0, help = "이 초만큼 돌고 멈춤. 0이면 멈출 때까지")
    ap.add_argument("--local-dir", default = "results/live", help = "--no-upload일 때 기록을 쓸 폴더")
    ap.add_argument("--pace-delay", type = float, default = 6.0, help = "라이브 조각을 고르게 풀기 위한 지연 초")
    ap.add_argument("--bench-encode", action = "store_true", help = "측정용: 송출 대신 인코딩 결과를 버림")
    return ap.parse_args()

def detector(cfg, device):
    '''설정의 [model]로 "프레임 -> 결과" 함수를 만듦 (analyze_video와 같은 함수)'''
    import torch
    if device is None:
        device = "0" if torch.cuda.is_available() else "cpu"            # GPU가 있으면 GPU
    m = cfg["model"]
    a = argparse.Namespace(weights = m["weights"], task = m["task"], imgsz = m["imgsz"], conf = m["conf"],
                           device = device, sam_config = "configs/sam2.1/sam2.1_hiera_t.yaml",
                           sam_checkpoint = "weights/sam2.1_hiera_tiny.pt")  # SAM 2는 two-stage일 때만 씀
    return make_detector(a), device

def tool(name):
    '''.venv 안의 도구 경로 (작업 스케줄러는 .venv를 켜지 않고 실행하므로 PATH에 없음)'''
    exe = Path(sys.executable).with_name(name + ".exe")                 # .venv\Scripts\streamlink.exe
    return str(exe) if exe.exists() else name

def main():
    a = parse_args()
    try:
        cfg = load_config(resolve(a.config))                            # 기본값 채우기·비밀값 거부
    except (ConfigError, FileNotFoundError) as e:
        sys.exit(f"[중단] {e}")
    upload_on = cfg["upload"]["enabled"] and not a.no_upload            # 설정이 켜져 있어도 옵션으로 끔
    cast_on = cfg["broadcast"]["enabled"] and not a.no_broadcast
    if cast_on and not cfg["upload"]["bucket"]:                         # 시청 신호는 기록 버킷에 있음
        sys.exit("[중단] 송출하려면 upload.bucket이 있어야 함 (시청 신호를 읽음)")
    rules, video, model = cfg["rules"], cfg["video"], cfg["model"]
    started = time.time()
    run_id = make_run_id(cfg["worker"], started)                        # 시작할 때마다 새 run_id
    stop_flag = threading.Event()

    def stop():
        return stop_flag.is_set() or (a.duration > 0 and time.time() - started >= a.duration)

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):                      # Ctrl+C, 종료 신호, 콘솔 닫기
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop_flag.set())

    import cv2
    import numpy as np
    detect, device = detector(cfg, a.device)
    detect(np.zeros((video["height"], video["width"], 3), dtype = np.uint8))  # 느린 첫 추론을 미리

    # ---------- 수신: 파일(가짜 입력) 또는 YouTube 라이브 ----------
    if a.source:
        path = resolve(a.source)
        if not path.exists():
            sys.exit(f"[중단] 영상이 없음: {path}")
        open_cap, replay_fps = (lambda: cv2.VideoCapture(str(path))), a.replay_fps  # 끝나면 read_loop가 다시 엶
        time_source = lambda: "receive"                                 # 파일은 받은 시각
    else:
        runners = [("streamlink", streamlink_runner(exe = tool("streamlink"))),
                   ("yt-dlp", ytdlp_runner(exe = tool("yt-dlp")))]       # streamlink 실패하면 yt-dlp
        opener = LiveOpener(cfg["source"]["url"], runners, http_fetch(), lambda url: cv2.VideoCapture(url),
                            now = time.time)
        open_cap, replay_fps = opener, None
        time_source = lambda: opener.time_source                        # 마지막 연결의 "stream" | "receive"

    # ---------- 업로드: S3 또는 로컬 폴더 ----------
    if upload_on:
        put, spool = make_s3_put(cfg["upload"]["aws_profile"], cfg["upload"]["bucket"]), cfg["spool"]["dir"]
        where = f"S3 {cfg['upload']['bucket']}/{cfg['upload']['prefix']}"
    else:
        local = resolve(a.local_dir)
        put, spool = local_put(local), str(local / "_spool")             # 실제 대기열과 섞이지 않게
        where = f"로컬 {local}"
    uploader = Uploader(put, spool, now = time.time, prefix = cfg["upload"]["prefix"],
                        max_age_hours = cfg["spool"]["max_age_hours"])
    pump = UploadPump(uploader, now = time.time, heartbeat_seconds = cfg["upload"]["heartbeat_seconds"],
                      series_seconds = cfg["upload"]["series_seconds"])

    # ---------- 송출: 송출 키는 메모리에만 ----------
    caster = None
    if a.bench_encode:
        caster = Broadcaster(lambda: null_args(video), size = (video["width"], video["height"]))
    elif cast_on:
        try:
            key = ssm_stream_key(cfg["upload"]["aws_profile"], cfg["broadcast"]["stream_key_param"])
        except Exception as e:
            sys.exit(f"[중단] 송출 키를 읽지 못함: {type(e).__name__}")   # 오류 종류만
        caster = Broadcaster(lambda: ffmpeg_args(video, cfg["broadcast"]["ingest_endpoint"], key),
                             size = (video["width"], video["height"]))

    def broadcasting():
        return caster is not None and caster.alive()

    def status(t):
        '''상태 줄에 쓸 값. t = 지금 그릴 프레임의 원본 시각'''
        return {"model": model["name"], "fps": rules["fps"], "frame_t": t, "lag": time.time() - t,
                "time_source": time_source()}

    current = {"frame": None}                                           # 지금 분석 중인 원본 프레임 (사진용)

    def snapshot(eid, result, key = None):
        '''
            분석 프레임에 마스크를 그려 사진으로 올림. Key가 없으면 확정 사진. 있으면 경고 사진 경로
        '''
        frame = current["frame"]
        if frame is not None:
            lay = layout(result, status(result["t"]), (frame.shape[1], frame.shape[0]))
            upload_snapshot(pump, eid, draw(frame, lay), key = key)                # pump에 넣기만 함

    session = LiveSession(run_id, model, rules, pump, time_source = time_source, snapshot = snapshot,
                          alert = cfg["alert"], camera = camera_of(cfg["upload"]["prefix"]),
                          source = cfg["source"]["name"])

    def on_frame(frame, t):
        '''수신 스레드: 모든 프레임에 최신 결과를 그려 송출·창으로 (둘 다 아니면 그리지 않음)'''
        casting = broadcasting()
        if not casting and not a.show:
            return
        out = draw(frame, layout(session.latest(), status(t), (frame.shape[1], frame.shape[0])))
        if casting:
            caster.push(out)                                            # 기다리지 않음 (대기열)
        if a.show:
            cv2.imshow("smoke-live", out)
            if cv2.waitKey(1) & 0xFF == ord("q"):                       # 창에서 q를 누르면 멈춤
                stop_flag.set()

    def control_loop():
        '''제어 스레드: poll_seconds마다 시청 신호 -> 송출 켜기·끄기'''
        ctl = cfg["control"]
        list_keys, get_json = s3_viewer_io(cfg["upload"]["aws_profile"], cfg["upload"]["bucket"],
                                           cfg["upload"]["prefix"])
        state = new_state()
        while not stop():
            now = time.time()
            state = control_tick(state, lambda: read_viewers(list_keys, get_json, now = now,
                                                             within = ctl["linger_seconds"]),
                                 now, ctl, caster.ensure)
            stop_flag.wait(ctl["poll_seconds"])                         # 멈추면 바로 깸

    # ---------- 시작 ----------
    w = Path(model["weights"])
    model_info = {**model, "weights": f"{w.parent.parent.name}/{w.name}"}  # 계약 모양 (개인 경로를 올리지 않음)
    pump.put_json(run_key(run_id), run_record(run_id, started, cfg["worker"], cfg["source"]["name"],
                                              model_info, rules, video))  # 실행 정보 1회 (T036)
    latest = LatestFrame()

    def emit(frame, t):
        '''
            고르게 풀림 프레임: 분석용 최신 프레임으로 넣고, 그려서 송출창으로
        '''
        latest.put(frame, t)
        on_frame(frame, t)

    pacer = Pacer(emit, now = time.time, delay = 0.5 if a.source else a.pace_delay)
    threads = [threading.Thread(target = read_loop, daemon = True,
                                kwargs = dict(open_cap = open_cap, latest = pacer, stop = stop, 
                                              now = time.time, sleep = time.sleep, replay_fps = replay_fps)),
                            threading.Thread(target = pump.run, daemon = True, 
                                             args = (session, broadcasting, stop, stop_flag.wait)),
                            threading.Thread(target = pacer.run, daemon = True, args = (stop, stop_flag.wait))]

    if caster and not a.bench_encode:
        threads.append(threading.Thread(target = control_loop, daemon = True))
    for th in threads:
        th.start()
    if a.bench_encode:
        caster.ensure(True)
    print(f"시작: {run_id}  카메라 {cfg['source']['name']}  모델 {model['name']}({device})  "
          f"기록 {where}  송출 {'시청 시' if caster else '끔'}  (Ctrl+C로 멈춤)")

    # ---------- 분석 (메인 스레드) ----------
    def remember(frames):
        '''분석 프레임을 지나가며 기억 (경보 사진용)'''
        for t, frame in frames:
            if frame is not None:
                current["frame"] = frame
            yield t, frame

    frames = remember(sample_latest(latest, rules["fps"], now = time.time, sleep = time.sleep, stop = stop,
                                    max_wait = rules["max_gap"]))
    records = analyze_iter(frames, detect, dt = 1 / rules["fps"], thr_on = rules["thr_on"], n_on = rules["n_on"],
                           m_off = rules["m_off"], window = 1, max_gap = rules["max_gap"])
    n_frames = 0
    for kind, n, item in records:                                       # 멈추면 진행 중 이벤트가 stopped로 닫힘
        session.handle(kind, n, item)
        n_frames += kind == "frame"

    # ---------- 정리: 송출 끄고 남은 기록(종료 이벤트 포함)을 올림 ----------
    stop_flag.set()
    if caster:
        caster.stop()
    threads[1].join(timeout = 60)                                       # 업로드 스레드가 하던 일을 끝낼 때까지
    if not threads[1].is_alive():
        pump.tick(session, broadcasting, force = True)                  # 마지막으로 모두 올림
    if a.show:
        cv2.destroyAllWindows()
    print(f"멈춤: {run_id}  분석 프레임 {n_frames}장  대기열 {len(uploader.pending())}개  "
        f"고르게 풀기에서 버린 프레임 {pacer.dropped}장")

if __name__ == "__main__":
    main()