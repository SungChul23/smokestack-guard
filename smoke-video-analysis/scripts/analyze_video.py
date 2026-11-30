'''
- 영상 한 개를 분석해 연기 이벤트(Json), 프레임 면적(csv), 확인용 오버레이 영상(mp4)을 만듦
'''
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.temporal import sample_indices
from src.video_pipeline import analyze

def parse_args():
    ap = argparse.ArgumentParser(description = "영상 연기 분석")
    ap.add_argument("--video", required = True, help = "분석할 영상 파일")
    ap.add_argument("--weights", default = "runs/ijmond_ft_v2_neg300_640/weights/best.pt", help = "Detection 가중치 (D05)")
    ap.add_argument("--imgsz", type = int, default = 640, help = "추론 입력 크기")
    ap.add_argument("--conf", type = float, default = 0.15, help = "신뢰도 임계값 (D08에서 kooks_1_val로 고른 값)")
    ap.add_argument("--fps", type = float, default = 2.0, help = "분석할 초당 프레임 수")
    ap.add_argument("--thr-on", type = float, default = 0.01, help = "연기로 볼 면적(%%). 0.01 = 박스가 하나라도 있으면")
    ap.add_argument("--thr-off", type = float, default = None, help = "꺼짐 면적(%%). 없으면 thr-on과 같음")
    ap.add_argument("--n-on", type = int, default = 3, help = "이 프레임 수만큼 연속이면 시작 (2fps에서 3 = 1.5초)")
    ap.add_argument("--m-off", type = int, default = 4, help = "이 프레임 수만큼 연속으로 없으면 끝 (2fps에서 4 = 2초)")
    ap.add_argument("--window", type = int, default = 5, help = "면적 평활화 창 (기록용 곡선)")
    ap.add_argument("--device", default = "0", help = "GPU 번호 또는 cpu")
    ap.add_argument("--out-dir", default = "results/video", help = "결과 저장 폴더")
    ap.add_argument("--overlay", action = "store_true", help = "박스와 면적을 그린 확인용 영상도 저장")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def read_frames(path, fps):
    '''
        영상에서 fps 간격으로 고른 (시각, 프레임)을 하나씩 돌려줌
    '''
    import cv2
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        sys.exit(f"[중단] 영상을 열 수 없습니다: {path}")
    src_fps = cap.get(cv2.CAP_PROP_FPS)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if src_fps <= 0 or n < 1:
        sys.exit(f"[중단] fps 또는 프레임 수를 읽지 못함: fps = {src_fps}, frames = {n}")
    wanted = set(sample_indices(n, src_fps, fps)[0])
    i = 0
    while cap.grab():
        if i in wanted:
            ok, frame = cap.retrieve()
            if ok:
                yield i / src_fps, frame
        i += 1
    cap.release()

def video_info(path):
    import cv2
    cap = cv2.VideoCapture(str(path))
    info = {"src_fps": cap.get(cv2.CAP_PROP_FPS), "frames": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
             "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}
    cap.release()
    return info

def write_overlay(path, rows, fps, out_path):
    '''
        고른 프레임에 박스, 시각, 면적, 이벤트 여부를 그려 mp4로 저장
    '''
    import cv2
    writer = None
    for (t, frame), r in zip(read_frames(path, fps), rows):
        h, w = frame.shape[:2]
        if writer is None:
            writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        for cx, cy, bw, bh in r["boxes"]:
            p0 = (int((cx - bw / 2) * w), int((cy - bh / 2) * h))
            p1 = (int((cx + bw / 2) * w), int((cy + bh / 2) * h))
            cv2.rectangle(frame, p0, p1, (0, 0, 255), 3)
        label = f"t = {t:6.1f}s A = {r['area']:5.2f}% smooth = {r['area_smooth']:5.2f}%"
        color = (0, 0, 255) if r["active"] else (255, 255, 255)    
        cv2.rectangle(frame, (0, 60), (w, 120), (0, 0, 0), -1)
        cv2.putText(frame, label + ("  SMOKE" if r["active"] else ""), (20, 105), cv2.FONT_HERSHEY_SIMPLEX, 1.2, color, 3)
        writer.write(frame)
    if writer is not None:
        writer.release()

def main():
    a = parse_args()
    video, weights, out_dir = resolve(a.video), resolve(a.weights), resolve(a.out_dir)
    if not video.exists():
        sys.exit(f"[중단] 영상이 없음: {video}")
    if not weights.exists():
        sys.exit(f"[중단] 가중치가 없음: {weights}")
    out_dir.mkdir(parents = True, exist_ok = True)

    from ultralytics import YOLO
    model = YOLO(str(weights))

    def detect(frame):
        res = model.predict(frame, imgsz = a.imgsz, conf = a.conf, device = a.device, verbose = False)[0]
        return res.boxes.xywhn.tolist()

    rows, events = analyze(read_frames(video, a.fps), detect, dt = 1 / a.fps, thr_on = a.thr_on,
                           n_on = a.n_on, m_off = a.m_off, thr_off = a.thr_off, window = a.window)
    stem = video.stem
    settings = {k: v for k, v in vars(a).items() if k not in ("video", "out_dir", "overlay", "device")}
    result = {"video": video.name, **video_info(video), "analyzed_frames": len(rows),
              "settings": settings, "events": [e.to_dict() for e in events]}
    (out_dir / f"{stem}_events.json").write_text(json.dumps(result, ensure_ascii = False, indent = 2), encoding = "utf-8")
    with open(out_dir / f"{stem}_timeline.csv", "w", newline = "", encoding = "utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames = ["t", "n_boxes", "area", "area_smooth", "active"], extrasaction = "ignore")
        w.writeheader()
        w.writerows(rows)

    print(f"분석 프레임 {len(rows)}장, 이벤트{len(events)}개")
    for i, e in enumerate(events):
        print(f"  #{i}: {e.start:7.1f}s ~ {e.end:7.1f}s ({e.duration:5.1f}s) 최대 {e.max_area:5.2f}% 확정 {e.confirmed_at:.1f}s [{e.ended_by}]")
    print("저장:", out_dir / f"{stem}_events.json", "/", out_dir / f"{stem}_timeline.csv")

    if a.overlay:
        out = out_dir / f"{stem}_overlay.mp4"
        write_overlay(video, rows, a.fps, out)
        print("오버레이: ", out)

if __name__ == "__main__":
    main()
    