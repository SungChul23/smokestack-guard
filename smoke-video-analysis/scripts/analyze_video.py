'''
- 영상 한 개를 분석해 연기 이벤트(Json), 프레임 면적(csv), 확인용 오버레이 영상(mp4)을 만듦
'''
import argparse
import csv
import json
import sys
import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.temporal import sample_indices
from src.video_pipeline import analyze, latest_row_index
from src.seg_labels import mask_area_polys

def parse_args():
    ap = argparse.ArgumentParser(description = "영상 연기 분석")
    ap.add_argument("--video", required = True, help = "분석할 영상 파일")
    ap.add_argument("--weights", default = None, help = "없으면 detect는 D05, seg는 S01")
    ap.add_argument("--imgsz", type = int, default = 640, help = "추론 입력 크기")
    ap.add_argument("--conf", type = float, default = None, help = "없으면 detect 0.15(D08에서 고른 값), seg 0.25(Ultralytics 기본값, 운영값 미정)")
    ap.add_argument("--fps", type = float, default = 2.0, help = "분석할 초당 프레임 수")
    ap.add_argument("--thr-on", type = float, default = 0.01, help = "연기로 볼 면적(%%). 0.01 = 박스가 하나라도 있으면")
    ap.add_argument("--thr-off", type = float, default = None, help = "꺼짐 면적(%%). 없으면 thr-on과 같음")
    ap.add_argument("--n-on", type = int, default = 3, help = "이 프레임 수만큼 연속이면 시작 (2fps에서 3 = 1.5초)")
    ap.add_argument("--m-off", type = int, default = 4, help = "이 프레임 수만큼 연속으로 없으면 끝 (2fps에서 4 = 2초)")
    ap.add_argument("--window", type = int, default = 5, help = "면적 평활화 창 (기록용 곡선)")
    ap.add_argument("--device", default = "0", help = "GPU 번호 또는 cpu")
    ap.add_argument("--out-dir", default = "results/video", help = "결과 저장 폴더")
    ap.add_argument("--overlay", action = "store_true", help = "박스와 면적을 그린 확인용 영상도 저장")
    ap.add_argument("--task", default = "detect", choices = ["detect", "seg", "two-stage"], help = "detect: D05 박스, seg: S01 마스크, two-stage: D05 박스 -> SAM 2 마스크")
    ap.add_argument("--sam-config", default = "configs/sam2.1/sam2.1_hiera_t.yaml", help = "two-stage용 SAM 2 설정")
    ap.add_argument("--sam-checkpoint", default = "weights/sam2.1_hiera_tiny.pt", help = "two-stage용 SAM 2 가중치")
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

def write_overlay(path, rows, out_path):
    '''
        원본 영상의 모든 프레임을 원래 속도로 저장하면서,
        각 프레임에 그 시각까지 가장 최근 분석 결과(마스크, 박스, 면적, 이벤트 여부)를 그림
    '''
    import cv2
    cap = cv2.VideoCapture(str(path))
    src_fps = cap.get(cv2.CAP_PROP_FPS)
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), src_fps, (w, h))
    row_times = [r["t"] for r in rows]
    i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = i / src_fps
        if rows:
            r = rows[latest_row_index(row_times, t)]
            if r["polys"]:
                # 연기 마스크를 반투명 빨간색으로 칠함 (0~1 좌표 -> 프레임 픽셀)
                layer = frame.copy()
                for poly in r["polys"]:
                    pts = np.array([(x * w, y * h) for x, y in poly], dtype = np.int32)
                    cv2.fillPoly(layer, [pts], (0, 0, 255))
                frame = cv2.addWeighted(layer, 0.4, frame, 0.6, 0)
            for cx, cy, bw, bh in r["boxes"]:
                p0 = (int((cx - bw / 2) * w), int((cy - bh / 2) * h))
                p1 = (int((cx + bw / 2) * w), int((cy + bh / 2) * h))
                cv2.rectangle(frame, p0, p1, (0, 0, 255), 3)
            label = f"t = {t:6.1f}s A = {r['area']:5.2f}% smooth = {r['area_smooth']:5.2f}%"
            color = (0, 0, 255) if r["active"] else (255, 255, 255)
            cv2.rectangle(frame, (0, 60), (w, 120), (0, 0, 0), -1)
            cv2.putText(frame, label + ("  SMOKE" if r["active"] else ""), (20, 105), cv2.FONT_HERSHEY_SIMPLEX, 1.2, color, 3)
        writer.write(frame)
        i += 1
    cap.release()
    writer.release()

def main():
    a = parse_args()
    if a.weights is None:
        a.weights = "runs/ijmond_seg_s01/weights/best.pt" if a.task == "seg" else "runs/ijmond_ft_v2_neg300_640/weights/best.pt"
    if a.conf is None:
        a.conf = 0.25 if a.task == "seg" else 0.15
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

    def segment(frame):
        from ultralytics.utils.ops import scale_masks
        res = model.predict(frame, imgsz = a.imgsz, conf = a.conf, device = a.device, verbose = False)[0]
        if res.masks is None:
            return {"boxes": [], "area": 0.0, "polys": []}
        h, w = frame.shape[:2]
        mh = round(h * 480 / w)                                         # 가로 480으로 줄인 크기에서 넓이 계산 (화면 비율 유지)
        m = scale_masks(res.masks.data[None], (mh, 480))[0] > 0.5       # 모델 입력 크기 마스크 -> 여백 제거 후 축소
        area, polys = mask_area_polys(m.any(0).cpu().numpy())           # 여러 덩어리를 합친 연기 넓이
        return {"boxes": res.boxes.xywhn.tolist(), "area": area, "polys": polys}

        predictor = None
    if a.task == "two-stage":
        from sam2.build_sam import build_sam2
        from sam2.sam2_image_predictor import SAM2ImagePredictor
        predictor = SAM2ImagePredictor(build_sam2(a.sam_config, str(resolve(a.sam_checkpoint)), device = "cuda"))

    def two_stage(frame):
        import cv2
        import torch
        res = model.predict(frame, imgsz = a.imgsz, conf = a.conf, device = a.device, verbose = False)[0]
        if len(res.boxes) == 0:                                         # D05가 연기를 못 찾으면 SAM 2도 돌리지 않음
            return {"boxes": [], "area": 0.0, "polys": []}
        with torch.inference_mode(), torch.autocast("cuda", dtype = torch.bfloat16):
            predictor.set_image(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))    # 프레임 인코딩은 한 번만
            ms, _, _ = predictor.predict(box = res.boxes.xyxy.cpu().numpy(), multimask_output = False)
        ms = ms.reshape(-1, *ms.shape[-2:])                             # 박스 1개면 (1, H, W), 여러 개면 (N, 1, H, W)
        h, w = frame.shape[:2]
        union = cv2.resize(ms.any(0).astype(np.uint8), (480, round(h * 480 / w)), interpolation = cv2.INTER_NEAREST)
        area, polys = mask_area_polys(union)                            # 여러 박스의 마스크를 합친 연기 넓이
        return {"boxes": res.boxes.xywhn.tolist(), "area": area, "polys": polys}

    fn = {"detect": detect, "seg": segment, "two-stage": two_stage}[a.task]
    rows, events = analyze(read_frames(video, a.fps), fn, dt = 1 / a.fps, thr_on = a.thr_on,
                           n_on = a.n_on, m_off = a.m_off, thr_off = a.thr_off, window = a.window)
    stem = f"{video.stem}_{a.task}"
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
        write_overlay(video, rows, out)
        print("오버레이: ", out)

if __name__ == "__main__":
    main()
    