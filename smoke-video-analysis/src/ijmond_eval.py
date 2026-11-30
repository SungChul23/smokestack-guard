import re

# 박스는 모두 (x1, y1, x2, y2) 픽셀 좌표

# 파일명에서 카메라 구분
def camera_of(name):
    m = re.match(r"(kooks_\d|hoogovens_\d_\d)", name)   # 파일명 맨 앞이 카메라 이름 형식인지 확인
    return m.group(1) if m else "unknown"                                  # 맞으면 카메라 이름, 아니면 unknown

# 두 박스가 넓이가 있게 겹치는지 
def _overlap(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])  # 가로 겹침과 세로 겹침이 모두 0보다 클 때만 True

# 겹치는 박스를 하나로 합침
def merge_boxes(boxes):
    boxes = [tuple(b) for b in boxes]                                                       # 원본 목록을 건드리지 않도록 복사
    changed = True                                                                                       # 한 번이라도 합쳤으면 처음부터 다시 훑음
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):                                                           # 모든 박스 쌍을 한 번씩 비교
                if _overlap(boxes[i], boxes[j]):
                    a, b = boxes[i], boxes[j]
                    boxes[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))      # 두 박스를 감싸는 사각형으로 교체

                    del boxes[j]                                                                         # 합쳐진 나머지 한 박스는 삭제
                    changed = True
                    break                                                                                # 목록이 바껴 안쪽 반복 중단
            if changed: 
                break                                                                                    # 바깥 반복도 중단하고 처음부터 다시 훑기
    return boxes

# 이미지 밖으로 나간 부분을 잘라냄
def clip_box(box, w, h):
    x1, y1 = max(box[0], 0), max(box[1], 0)             # 왼쪽 위는 0 아래로 내려가지 못함
    x2, y2 = min(box[2], w), min(box[3], h)             # 오른쪽 아래는 이미지 크기를 넘지 못함
    return (x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None      # 넓이가 남아 있다면 박스를 돌려줌

# 픽셀 박스를 YOLO 라벨 값으로
def to_yolo(box, w, h):
    x1, y1, x2, y2 = box
    return ((x1 + x2) / 2 / w, (y1 + y2) / 2/ h,                  # 박스 중심 좌표를 0~1로                
            (x2 - x1) / w, (y2 - y1) / h)                         # 박스 폭과 높이를 0~1로

# COCO 라벨을 이미지별 박스 목록으로
def boxes_by_image(coco):
    names = {i["id"]: i["file_name"] for i in coco["images"]}   # 이미지 번호 -> 파일명
    out = {n: [] for n in names.values()}            # 모든 이미지를 빈 목록으로 먼저 만듦
    for a in coco["annotations"]:                                     
        x, y, w, h = a["bbox"]                    # coco는 [왼쪽, 위, 폭, 높이]
        out[names[a["image_id"]]].append((x, y, x + w, y + h))        # 모서리 형식으로 바꿔 해당 이미지에 추가
    return out