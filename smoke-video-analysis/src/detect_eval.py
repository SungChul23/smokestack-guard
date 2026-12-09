# 판단 기준
PASS_MAP50 = 0.5        # 이상이면 굴뚝에서도 쓸 만하다고 판단
FAIL_MAP50 = 0.2        # 미만이면 파인튜닝이 필요하다고 판단

# Precision과 Recall을 하나로 합친 F1
def f1(p, r):
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)       # 둘 다 0이면 0으로 나누게 되므로 0을 돌려줌

# mAP50 값으로 다음 행동을 정함
def judge(map50):
    if map50 >= PASS_MAP50:
        return "통과"   
    if map50 < FAIL_MAP50:
        return "미달"
    return "중간"

# 곡선에서 원하는 conf 위치의 값을 읽음
def at_conf(curve, conf):
    idx = min(max(round(conf * (len(curve) - 1)), 0), len(curve) - 1)       # conf를 칸 번호로 바꾸고 범위를 벗아나지 않게 함
    return float(curve[idx])

# 두 박스의 IoU
def iou(a, b):
    ax1, ay1, ax2, ay2 = a[0] - a[2] / 2, a[1] - a[3] / 2, a[0] + a[2] / 2, a[1] + a[3] / 2     # 모서리 좌표로 바꿈
    bx1, by1, bx2, by2 = b[0] -b[2] / 2, b[1] - b[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2      
    iw, ih = min(ax2, bx2) - max(ax1, bx1), min(ay2, by2) - max(ay1, by1)                                 # 겹친 부분의 폭과 높이
    if iw <= 0 or ih <= 0:                                                                                          
        return 0.0                                                                                                  # 안겹치면 0
    inter = iw * ih 
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)                                                              # 겹친 넓이 / 합친 넓이

# 한 이미지에서 기준 IoU 이상으로 맞은 정답 수와 예측 수
def match(gts, preds, thr):
    gt_found = sum(1 for g in gts if max((iou(g, p) for p in preds), default = 0) >= thr)                      # 예측 중 하나라도 걸친 정답
    pred_ok = sum(1 for p in preds if max((iou(p, g) for g in gts), default = 0) >= thr)                       # 정답 중 하나라도 걸친 예측
    return gt_found, pred_ok

# 이미지 목록 전체의 박스 단위, 이미지 단위 지표
def summarize(items, thrs = (0.3, 0.5)):
    '''
        items: [(정답 박스 목록, 예측 박스 목록), ...] 이미지마다 하나
        박스 단위: 기준 IoU별 재현율과 정밀도
        이미지 단위: 연기 있는 이미지 중 예측이 있는 비율
    '''
    n_gt = sum(len(g) for g, _ in items)
    n_pred = sum(len(p) for _, p in items)
    out = {}
    for t in thrs:
        found = ok = 0
        for g, p in items:
            a, b = match(g, p, t)
            found, ok = found + a, ok + b
        out[f"recall_iou{int(t * 100)}"] = found /n_gt if n_gt else None                # 정답이 없으면 계산 불가
        out[f"precision_iou{int(t * 100)}"] = ok / n_pred if n_pred else None           # 예측이 없으면 계산 불가
    smoke = [p for g, p in items if g]                                            # 연기 있는 이미지의 예측들
    bg = [p for g, p in items if not g]                                           # 연기 없는 이미지으 예측들
    out["img_recall"] = sum(1 for p in smoke if p) / len(smoke) if smoke else None
    out["img_false_alarm"] = sum(1 for p in bg if p) / len(bg) if bg else None
    out["n_smoke_img"], out["n_bg_img"] = len(smoke), len(bg)
    return out