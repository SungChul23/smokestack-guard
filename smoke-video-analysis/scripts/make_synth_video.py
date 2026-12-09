'''
kooks_1_val의 한 클립 이미지로 정답 시각을 아는 합성 영상과 정답 csv 생성
'''
import argparse
import csv
import re
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.synth_video import plan_frames

def parse_args():
    ap = argparse.ArgumentParser(description = "합성 연기 영상 만들기")
    ap.add_argument("--list", default = "data/ijmond_detect_eval/lists/kooks_1_val.txt", help = "이미지 목록 (학습에 안 쓴 것)")
    ap.add_argument("--match", default = "2024-10-31", help = "이 문자열이 들어간 이미지만 사용 (한 클립)")
    ap.add_argument("--fps", type = float, default = 10.0, help = "만들 영상의 fps")
    ap.add_argument("--hold", type = float, default = 1.0, help = "이미지 한 장을 보여줄 초")
    ap.add_argument("--out", default = "videos/synth_kooks1.mp4", help = "저장할 영상")
    return ap.parse_args()

def frame_no(path):
    '''
        파일 이름의 _frame_123_에서 프레임 번호를 꺼냄
    '''
    m = re.search(r"_frame_(\d+)", Path(path).name)
    return int(m.group(1)) if m else 0

def main():
    import cv2
    import numpy as np
    a = parse_args()
    lines = (ROOT / a.list).read_text(encoding = "utf-8").split()
    images = sorted([p for p in lines if a.match in Path(p).name], key = frame_no)
    if not images:
        sys.exit(f"[중단] '{a.match}' 이미지가 없음")
    first = cv2.imread(images[0])
    h, w = first.shape[:2]

    # 빈 6초 -> 연기 8초 -> 빈 6초 -> 연기 6초 -> 빈 4초
    segments = [("gap", 6), ("smoke", 8), ("gap", 6), ("smoke", 6), ("gap", 4)]
    frames, truth = plan_frames(segments, fps = a.fps, hold = a.hold)

    out = ROOT / a.out
    out.parent.mkdir(parents = True, exist_ok = True)
    writer = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"), a.fps, (w, h))
    gray = np.full((h, w, 3), 128, dtype = np.uint8)
    for kind, k in frames:
        if kind == "gap":
            writer.write(gray)
        else:
            img = cv2.imread(images[k % len(images)])
            writer.write(cv2.resize(img, (w, h)))
    writer.release()

    truth_path = out.with_name(out.stem + "_truth.csv")
    with open(truth_path, "w", newline = "", encoding = "utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(["video", "start_s", "end_s"])
        for s, e in truth:
            wr.writerow([out.name, s, e])
    print(f"이미지 {len(images)}장, 프레임 {len(frames)}개, 정답 {truth}")
    print("저장:", out, "/", truth_path)

if __name__ == "__main__":
    main()