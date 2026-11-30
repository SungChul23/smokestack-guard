'''
- 수증기 오경보 평가: 정답 연기와 겹치지 않는 예측 박스를 골라 사람이 분류 후 이미지 비율로 집계
'''
from collections import Counter

KINDS = ("steam", "smoke", "other")

def iou(a, b):
    '''
        픽셀 박스 (x1, y1, x2, y2) 두 개의 IoU
    '''
    iw = min(a[2], b[2]) - max(a[0], b[0])
    ih = min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union

def candidates(preds, gts, iou_max = 0.1):
    '''
        예측 중 모든 정답과의 IoU가 iou_max 미만인 것 (정답 연기와 무관한 예측)
        preds: [(박스, 점수)], gts: [박스]. 반환: [(박스, 점수, 가장 큰 IoU)]
    '''
    out = []
    for box, score in preds:
        best = max((iou(box, g) for g in gts), default = 0.0)
        if best < iou_max:
            out.append((box, score, best))
    return out

def expand(box, w, h, scale = 2.0):
    '''
        박스를 중심으로 scale배 넓히고 이미지 안으로 자름
    '''
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    bw, bh = (box[2] - box[0]) * scale, (box[3] - box[1]) * scale
    return (max(0, int(cx - bw / 2)), max(0, int(cy - bh / 2)), min(w, int(cx + bw / 2)), min(h, int(cy + bh / 2)))

def summarize(cand_rows, n_images):
    '''
        사람이 kind를 채운 후보 목록으로 집계
    '''
    if n_images < 1:
        raise ValueError("평가 이미지가 없음")
    boxes, images, todo = Counter(), {k: set() for k in KINDS}, 0
    for r in cand_rows:
        k = r.get("kind", "").strip().lower()
        if k not in KINDS:
            todo += 1
            continue
        boxes[k] += 1
        images[k].add(r["file"])
    return {"boxes": dict(boxes), "images": {k: len(v) for k, v in images.items()}, 
            "steam_image_rate": len(images["steam"]) / n_images, "unclassified": todo}