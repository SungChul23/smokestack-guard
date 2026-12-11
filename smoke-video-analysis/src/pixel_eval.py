'''
- 픽셀 기준 평가 계산: 덩어리를 만들지 않고 칠한 곳 합집합으로 비교 (spec 104 메모 6절 "픽셀 기준")
- 라이브 작업자와 같은 기준: 칠한 면적이 thr_area % 이상이면 "칠함"
'''
import numpy as np
from pathlib import Path

def pixel_stats(preds, gts, thr_area = 0.01):
    '''
        preds, gts: 같은 크기 bool 마스크 목록 -> 묶음 전체 픽셀 지표와 이미지 단위 지표
    '''
    inter = sum(int((p & g).sum()) for p, g in zip(preds, gts))
    union = sum(int((p | g).sum()) for p, g in zip(preds, gts))
    ps = sum(int(p.sum()) for p in preds)
    gs = sum(int(g.sum()) for g in gts)
    smoke = [i for i, g in enumerate(gts) if g.any()]                                   # 연기 있는 이미지
    per = [(preds[i] & gts[i]).sum() / max((preds[i] | gts[i]).sum(), 1) for i in smoke]
    hit = [preds[i].mean() * 100 >= thr_area for i in smoke]                            # 연기 이미지를 칠했나
    return {"iou": inter / max(union, 1), "dice": 2 * inter / max(ps + gs, 1),
            "p": inter / max(ps, 1), "r": inter / max(gs, 1),
            "img_recall": float(np.mean(hit)) if smoke else 0.0,
            "img_mean_iou": float(np.mean(per)) if smoke else 0.0, "n_smoke": len(smoke)}

def false_alarm(preds, thr_area = 0.01):
    '''
        연기 없는 이미지의 예측 마스크 목록 -> thr_area % 이상 칠한 이미지 비율
    '''
    return float(np.mean([p.mean() * 100 >= thr_area for p in preds]))

def label_path_of(img_path):
    '''
        이미지 경로 -> 라벨 경로: 경로의 마지막 "images"를 "labels"로, 확장자를 .txt로
    '''
    parts = list(Path(img_path).parts)
    k = len(parts) - 1 - parts[::-1].index("images")
    parts[k] = "labels"
    return Path(*parts).with_suffix(".txt")

def date_of(img_path):
    '''
        파일 이름의 날짜. "카메라_날짜..."모양이 아니면 파일 이름 그대로
    '''
    parts = Path(img_path).stem.split("__")
    return parts[1][:10] if len(parts) > 1 else parts[0]

def boxes_to_mask(lines, w, h):
    '''
        YOLO 상자 레벨 줄들 -> 상자 안을 체운 bool 마스크
    '''
    m = np.zeros((h, w), dtype = bool)
    for line in lines:
        v = line.split()
        if len(v) != 5:
            continue
        cx, cy, bw, bh = (float(x) for x in v[1:])
        x1, x2 = int(round((cx - bw / 2) * w)), int(round((cx + bw / 2) * w))
        y1, y2 = int(round((cy - bh / 2) * h)), int(round((cy + bh / 2) * h))
        m[max(y1, 0):min(y2, h), max(x1, 0):min(x2, w)] = True
    return m

def recall_at_fa(hits, fas, target):
    '''
        hits: (연기 이미지, 임계값) bool "맞음", fas: (연기 없는 이미지, 임계값) bool "칠함"
        만족하는 임계값이 없으면 (0.0, None, None)
    '''
    rec, fa = hits.mean(0), fas.mean(0)
    ok = [j for j in range(len(fa)) if fa[j] <= target + 1e-12]
    if not ok:
        return 0.0, None, None
    j = max(ok, key = lambda k: (rec[k], -fa[k]))
    return float(rec[j]), float(fa[j]), j

def paired_bootstrap(pos_groups, neg_groups, a, b, target, n = 2000, seed = 0):
    '''
        a, b: 모델별 (hits, fas). 날짜 묶음으로 다시 뽑아 두 모델의 주지표 차이(b - a) 분포를 냄
        표본마다 임계값을 같은 규칙으로 다시 고름 -> (차이, 95%상,하한)
    '''
    rng = np.random.default_rng(seed)
    groups = sorted(set(pos_groups) | set(neg_groups))
    pos_idx = {g: [i for i, x in enumerate(pos_groups) if x == g] for g in groups}
    neg_idx = {g: [i for i, x in enumerate(neg_groups) if x == g] for g in groups}
    diffs = []
    for _ in range(n):
        pick = [groups[k] for k in rng.integers(0, len(groups), len(groups))]
        P = [i for g in pick for i in pos_idx[g]]
        N = [i for g in pick for i in neg_idx[g]]
        if not P or not N:
            continue
        ra = recall_at_fa(a[0][P], a[1][N], target)[0]
        rb = recall_at_fa(b[0][P], b[1][N], target)[0]
        diffs.append(rb - ra)
    point = recall_at_fa(*b, target)[0] - recall_at_fa(*a, target)[0]
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return float(point), float(lo), float(hi)