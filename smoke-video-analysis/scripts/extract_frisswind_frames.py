'''
- Frisswind 재생목록 영상 (2022~2023)을 받아 학습 후보 프레임과 기록을 만듦
'''
import argparse
import csv
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.frisswind import in_train_period, sample_times, is_near_duplicate, frame_name

def parse_args():
    ap = argparse.ArgumentParser(description = "FrisseWind 학습 후보 프레임 추출")
    ap.add_argument("--cams", nargs = "+", default = ["kofa1", "hoogovens67"], help = "videos_<카메라>.tsv의 카메라 이름")
    ap.add_argument("--list-dir", default = "data/frissewind", help = "영상 목록 tsv 폴더")
    ap.add_argument("--video-dir", default = "data/frissewind/videos", help = "영상을 받을 폴더")
    ap.add_argument("--out-dir", default = "data/frissewind/frames", help = "프레임을 저장할 폴더")
    ap.add_argument("--every", type = float, default = 15, help = "프레임 간격(초)")
    ap.add_argument("--start", type = float, default = 2, help = "첫 프레임 시각(초). 영상 맨 앞 검은 화면 피하기")
    ap.add_argument("--max-per-video", type = int, default = 5, help = "영상당 최대 프레임 수")
    ap.add_argument("--dup-thr", type = float, default = 4.0, help = "직전 저장 프레임과 평균 밝기 차이가 이보다 작으면 건너뜀")
    ap.add_argument("--height", type = int, default = 360, help = "받을 영상 최대 높이")
    ap.add_argument("--limit", type = int, default = None, help = "카메라당 처리할 영상 수 (시험용)")
    ap.add_argument("--keep-video", action = "store_true", help = "프레임을 뽑은 뒤 영상을 지우지 않음")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def download(vid, out_path, height):
    if out_path.exists():
        return True
    cmd = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "-f", f"bv*[height<={height}][ext=mp4]/b[height<={height}]",
           "-o", str(out_path), f"https://www.youtube.com/watch?v={vid}"]
    return subprocess.run(cmd).returncode == 0 and out_path.exists()

def extract(video_path, times, dup_thr):
    '''
        정한 시각으 프레임을 읽어 (시각, 프레임) 목록으로 돌려줌. 
        직전 저장 프레임과 거의 같으면 건너뜀
    '''
    import cv2
    cap = cv2.VideoCapture(str(video_path))
    kept, prev = [], None
    for t in times:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90))
        if prev is not None and is_near_duplicate(small, prev, thr = dup_thr):
            continue
        kept.append((t, frame))
        prev = small
    cap.release()
    return kept

def main():
    import cv2
    a = parse_args()
    list_dir, video_dir, out_dir = resolve(a.list_dir), resolve(a.video_dir), resolve(a.out_dir)
    video_dir.mkdir(parents = True, exist_ok = True)
    out_dir.mkdir(parents = True, exist_ok = True)
    manifest = out_dir / "manifest.csv"
    done = set()
    if manifest.exists():
        with open(manifest, encoding = "utf-8-sig") as f:
            done = {r["video_id"] for r in csv.DictReader(f)}
    new_file = not manifest.exists()
    with open(manifest, "a", newline = "", encoding = "utf-8-sig") as mf:
        w = csv.DictWriter(mf, fieldnames = ["file", "cam", "date", "video_id", "t", "title"])
        if new_file:
            w.writeheader()
        for cam in a.cams:
            with open(list_dir / f"videos_{cam}.tsv", encoding = "utf-8") as f:
                rows = [r for r in csv.DictReader(f, delimiter = "\t") if in_train_period(r["date"]) and r["duration_s"] not in ("", "NA")]
            rows = rows[:a.limit] if a.limit else rows
            print(f"{cam}: 학습 기간 영상 {len(rows)}개")
            for i, r in enumerate(rows):
                if r["id"] in done:
                    continue
                vpath = video_dir / f"{cam}_{r['date']}_{r['id']}.mp4"
                if not download(r["id"], vpath, a.height):
                    print(f"  [건너뜀] 받지 못함: {r['id']}")
                    continue
                times = sample_times(float(r["duration_s"]), every = a.every, start= a.start, max_n = a.max_per_video)
                for t, frame in extract(vpath, times, a.dup_thr):
                    name = frame_name(cam, r["date"], r["id"], t)
                    cv2.imwrite(str(out_dir / name), frame)
                    w.writerow({"file": name, "cam": cam, "date": r["date"], "video_id": r["id"], "t": t, "title": r["title"]})
                mf.flush()
                if not a.keep_video:
                    vpath.unlink()
                print(f"  {i + 1}/{len(rows)} {r['date']} {r['id']}")
    print("저장: ", out_dir, "/", manifest)

if __name__ == "__main__":
    main()