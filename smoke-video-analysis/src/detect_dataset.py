# 접두어별로 따로 분할 ("AoF00012" -> "AoF", 12)
def parse_name(stem):
    i = len(stem)                           # 끝에서부터 거꾸로 훑을 위치
    while i > 0 and stem[i -1].isdigit():        # 뒤쪽의 숫자 부분이 어디서 시작하는지 찾음
        i -= 1                                   
    return stem[:i], int(stem[i:])               # 앞부분은 접두어, 뒷부분은 번호

# 연기 (0) 박스만 남김
def filter_smoke_labels(boxes):
    return [b for b in boxes if b[0] == 0]

# 이미지 종류 판정 (불꽃만 있는 이미지 구분)
def classify_image(boxes):
    classes = {b[0] for b in boxes}         # 이미지에 등장하는 클래스 집합
    if 0 in classes:                             # 연기가 하나라도 있으면 smoke
        return "smoke"
    if 1 in classes:                             # 연기 없이 불꽃만 있으면 fire_only
        return "fire_only"
    return "empty"                               # 아무 박스도 없으면 empty

# 불꽃만 있는 이미지를 뺌
def exclude_fire_only(items):
    return [i for i in items if i["kind"] != "fire_only"]

# 연기 이미지 비율(0~1)
def smoke_ratio(items):
    return sum(i["kind"] == "smoke" for i in items) / len(items) if items else 0.0  # 비어있으면 0으로 나눔 방지

# blocks10 분할 (학습, 검증, 경계제외 세 묶음으로)
def split_items(items, val_ratio = 0.10, n_blocks = 10, gap = 5):
    train, val, dropped = [], [], []
    for prefix in sorted({i["prefix"] for i in items}):                                             # 접두어마다 따로 처리 (WEB, AoF, PublicDataset)
        rows = sorted((i for i in items if i["prefix"] == prefix), key = lambda i: i["num"])  # 번호 순으로 정렬
        n = len(rows)
        v = round(n * val_ratio)                                                               # 이 접두어에서 검증으로 땔 총 장수
        b = max(v // n_blocks, 1)                                                              # 블록 하나의 크기 (최소 1)
        starts = [int(k * (n - b) / (n_blocks- 1)) for k in range(n_blocks)]             # 번호 범위에 같은 간격으로 높은 블록 시작 위치 10개
        val_idx = {s + j for s in starts for j in range(b) if s + j < n}                  # 블록들이 차지하는 위치 전부
        near = {k for s in val_idx for k in range(s - gap, s + gap + 1)} - val_idx        # 검증 위치 양옆 gap 범위
        for k, r in enumerate(rows):
            if k in val_idx:                                                                        # 블록 안 -> 검증
                val.append(r)
            elif k in near:                                                                         # 블록 양옆 -> 학습에서도 뺌 (누수 방지)
                dropped.append(r)
            else:                                                                                   # 나머지 -> 학습
                train.append(r)
    return train, val, dropped

