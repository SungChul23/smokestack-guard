'''
- 실시간 영상에서 연기를 차장, 확정되는 순간 바로 알리고 기록을 JSON으로 이어 씀
- 입력(--source): stream 주소, 웹캠 번호, 영상 파일
- 출력: results/stream/<이름>_<시작 시각>_<task>.jsonl, 한 줄에 기록 하나
'''

import argparse
import json
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from analyze_video import fill_defaults, make_detector, resolve
from src.stream_source import LatestFrame, read_loop, sample_latest
from src.video_pipeline import analyze_iter
from src.video_source import is_url, source_label, source_name

def parse_args():
    ap = argparse.ArgumentParser(description = "실시간 영상 연기 분석")
    ap.add_argument("--source", required = True, help = "stream 주소, 웹캠 번호(0), 또는 영상 파일(실시간 속도로 재생)")
    ap.add_argument("--task", default = "seg", choices = ["detect", "seg", "two-stage"], help = "analyze_video.py와 같음")
    ap.add_argument("--weights", default = None, help = "없으면 detect는 D05, seg는 S07")
    ap.add_argument("--imgsz", type = int, default = 640, help = "추론 입력 크기")
    ap.add_argument("--conf", type = float, default = None, help = "없으면 0.15")
    ap.add_argument("--device", default = "cpu", help = "GPU 번호 또는 cpu")
    ap.add_argument("--sam-config", default = "configs/sam2.1/sam2.1_hiera_t.yaml", help = "two-stage용 SAM 2 설정")
    ap.add_argument("--sam-checkpoint", default = "weights/sam2.1_hiera_tiny.pt", help = "two-stage용 SAM 2 가중치")
    ap.add_argument("--fps", type = float, default = 2.0, help = "분석할 초당 프레임 수")
    ap.add_argument("--thr-on", type = float, default = 0.01, help = "연기로 볼 면적(%%)")
    ap.add_argument("--thr-off", type = float, default = None, help = "꺼짐 면적(%%). 없으면 thr-on과 같음")
    ap.add_argument("--n-on", type = int, default = 3, help = "이 프레임 수만큼 연속이면 시작")
    ap.add_argument("--m-off", type = int, default = 4, help = "이 프레임 수만큼 연속으로 없으면 끝")
    ap.add_argument("--max-wait", type = float, default = 10.0, help = "새 프레임이 이 초 넘게 없으면 끊김으로 보고 이벤트를 닫음")
    ap.add_argument("--duration", type = float, default = 0, help = "이 초만큼 돌고 멈춤. 0이면 Ctrl+C까지")
    ap.add_argument("--every-frame", action = "store_true", help = "프레임 기록도 JSONL에 씀 (면적 그래프용)")
    ap.add_argument("--out-dir", default = "results/stream", help = "기록 저장 폴더")
    return ap.parse_args()

def utc(t):
    '''
        epoch 초 -> "2026-12-07T05:12:30.500+00:00"
    '''
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec = "milliseconds")

def opener(source):
    '''
        source를 여는 함수와, 파일이면 실시간 흉내용 원본 fps를 불러옴
    '''
    import cv2
    if source.isdigit():
        return (lambda: cv2.VideoCapture(int(source))), None
    if is_url(source):
        return (lambda: cv2.VideoCapture(source.strip())), None
    path = resolve(source)
    if not path.exists():
        sys.exit(f"[중단] 영상이 없음: {path}")
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    cap.release()
    return (lambda: cv2.VideoCapture(str(path))), fps

def main():
    a = fill_defaults(parse_args())
    out_dir = resolve(a.out_dir)
    out_dir.mkdir(parents = True, exist_ok = True)
    started = time.time()
    name = "webcam" + a.source if a.source.isdigit() else source_name(a.source)
    out_path = out_dir / f"{name}_{datetime.fromtimestamp(started, timezone.utc):%Y%m%dT%H%M%SZ}_{a.task}.jsonl"

    detect = make_detector(a)
    import numpy as np
    detect(np.zeros((360, 640, 3), dtype = np.uint8))
    open_cap, replay_fps = opener(a.source)
    latest, stop_flag = LatestFrame(), threading.Event()

    def stop():
        return stop_flag.is_set() or (a.duration > 0 and time.time() - started >= a.duration)

    signal.signal(signal.SIGINT, lambda *_: stop_flag.set())

    reader = threading.Thread(target = read_loop, daemon = True, kwargs = dict(open_cap = open_cap, latest = latest, stop = stop, 
                                                                               now = time.time, sleep = time.sleep, replay_fps = replay_fps))
    reader.start()

    frames = sample_latest(latest, a.fps, now = time.time, sleep = time.sleep, stop = stop, max_wait = a.max_wait)
    records = analyze_iter(frames, detect, dt = 1 / a.fps, thr_on = a.thr_on, n_on = a.n_on, m_off = a.m_off, 
                           thr_off = a.thr_off, window = 1, max_gap = a.max_wait)
    label = name if a.source.isdigit() else source_label(a.source)
    settings = {k: v for k, v in vars(a).items() if k not in ("source", "out_dir", "device")}
    print(f"시작: {label} -> {out_path}  (Ctrl+C로 멈춤)")
    n_frames = 0
    with open(out_path, "a", encoding = "utf-8") as f:
        def write(rec):
            f.write(json.dumps(rec, ensure_ascii = False) + "\n")
            f.flush()                                               # 화면이 바로 읽을 수 있게 매번 디스크에 씀

        write({"type": "start", "utc": utc(started), "source": label, "settings": settings})
        for kind, n, item in records:
            if kind == "frame":
                n_frames += 1
                if a.every_frame:
                    write({"type": "frame", "t": item["t"], "utc": utc(item["t"]), "area": round(item["area"], 3),
                           "n_boxes": item["n_boxes"], "conf_max": item["conf_max"], "active": item["active"]})
            elif kind == "confirmed":
                write({"type": "confirmed", "event": n, "utc": utc(item["t"]), "start_utc": utc(item["start"]), **item})
                print(f"[경보] {utc(item['t'])} 연기 감지 확정 #{n}  면적 {item['area']:.2f}%  덩어리 {item['n_boxes']}개")
            elif kind == "ended":
                ev = item.to_dict()
                if ev["ended_by"] == "video_end":
                    ev["ended_by"] = "stopped"                      # stream에는 "영상 끝"이 없으므로 "분석 중지"로
                write({"type": "ended", "event": n, "start_utc": utc(ev["start"]), "end_utc": utc(ev["end"]), **ev})
                print(f"[종료] {utc(ev['end'])} 연기 #{n} 끝  지속 {ev['duration']:.1f}초  최대 {ev['max_area']:.2f}%  ({ev['ended_by']})")
        stop_flag.set()                                             # 읽는 스레드도 멈춤
    print(f"멈춤: 분석 프레임 {n_frames}장, 기록 {out_path}")

if __name__ == "__main__":
    main()