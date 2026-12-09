'''
- YOLO 정규화 박스 (cx, cy, w, h) -> 픽셀 박스 (x1, y1, x2, y2), 넓이 비율
- YOLO 라벨은 0~1 비율,  SAM 2 박스 프롬프트는 픽셀 좌표
- 라벨이 이미지 밖으로 나간 경우가 있어 잘라주지 않는다면 프롬프트가 어긋남
'''
def to_pixel(box, w, h):
    '''
        정규화 (cx, cy, w, h) -> 이미지 안으로 자른 픽셀 (x1, y1, x2, y2). 
        넓이가 없으면 None
    '''
    cx, cy, bw, bh = box
    x1, y1 = max((cx - bw / 2) * w, 0.0), max((cy - bh / 2) * h, 0.0)   # 왼쪽 위는 0아래로 가지 못함
    x2, y2 = min((cx + bw / 2) * w, float(w)), min((cy + bh / 2) * h, float(h))     # 오른쪽 아래는 이미지 크기를 넘지 못함
    if x2 <= x1 or y2 <= y1:                                                          # 잘랐을 때 넓이가 없는 경우
        return None
    return (x1, y1, x2, y2)

def area_ratio(px_box, w, h):
    '''
        픽셀 박스가 이미지에서 차지하는 비율(0~1)
    '''
    x1, y1, x2, y2 = px_box
    return (x2 - x1) * (y2 - y1) / (w * h)

def fire_points(smoke_px, fire_pxs):
    '''
        연기 박스와 겹치는 불꽃 박스마다, 겹친 영역의 중심점 목록
        SAM 2에 "여기는 연기가 아님"으로 줘서 불꽃까지 칠하지 않게 함
        겹친 영역의 중심을 쓰므로 점은 항상 연기 박스 안에 찍힘
    '''
    sx1, sy1, sx2, sy2 = smoke_px
    points = []
    for f in fire_pxs:
        if f is None:
            continue
        x1, y1 = max(sx1, f[0]), max(sy1, f[1])
        x2, y2 = min(sx2, f[2]), min(sy2, f[3])
        if x2 > x1 and y2 > y1:
            points.append(((x1 + x2) / 2, (y1 + y2) / 2))
    return points