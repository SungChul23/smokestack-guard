'''
- FrissWind 사건 영상에서 학습용 프레임을 고르는 규칙
- 평가셋과 같은 카메라를 학습에 사용하므로 시기로 나눠야 점수가 부풀지 않음
'''
import numpy as np
import random

TRAIN_START, TRAIN_END = "2022-01-01", "2024-01-01"

# 학습 기간 안의 영상인지
def in_train_period(date):
    return bool(date) and TRAIN_START <= date < TRAIN_END

# 영상 길이 안에서 start초부터 every초 간격으로, 최대 max_n개
def sample_times(duration, every, start = 0, max_n = None):
    times = []
    t = start
    while t < duration and (max_n is None or len(times) < max_n):
        times.append(t)
        t += every
    return times

# 같은 크기의 흑백 이미지 두 장의 평균 밝기 차이가 thr보다 작으면 거의 같은 프레임
def is_near_duplicate(a, b, thr = 4.0):
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) < thr

# 프레임 파일 이름. 시각은 0.1초 단위 정수로
def frame_name(cam, date, vid, t):
    return f"{cam}__{date}__{vid}__{round(t * 10):05d}.jpg"

# 영상마다 시각순으로 per_video장을 고르게 고름. 같은 파일 이름은 한 번만
def pick_frames(rows, per_video = 1):
    by_video = {}
    for r in {r["file"]: r for r in rows}.values():
        by_video.setdefault(r["video_id"], []).append(r)
    picked = []
    for vid in sorted(by_video):
        frames = sorted(by_video[vid], key = lambda r: float(r["t"]))
        n, k = len(frames), min(per_video, len(frames))
        picked += [frames[int((j + 0.5) * n / k)] for j in range(k)]
    return picked

# 날짜마다 학습/검증을 정함. 같은 날 영상은 장면이 비슷해서 한쪽에서만 사용
def split_by_date(dates, val_frac = 0.2, seed = 0):
    uniq = sorted(set(dates))
    n_val = max(1, round(len(uniq) * val_frac))
    val = set(random.Random(seed).sample(uniq, n_val))
    return {d: ("val" if d in val else "train") for d in uniq}

# 검수 결과에서 한 상자라도 fail인 이미지 
def seg_drop_files(review_rows):
    return {r["file"] for r in review_rows if r["verdict"].strip() == "fail"}

# 상자 밖 마스크를 0으로
def clip_to_box(mask, px_box):
    x1, y1, x2, y2 = (int(round(v)) for v in px_box)
    out = np.zeros_like(mask)
    out[y1:y2, x1:x2] = mask[y1:y2, x1:x2]
    return out