from pathlib import Path

# YOLO 라벨 파일 한 개를 박스 목록으로 변환
def read_label(path):   
    '''
        YOLO 라벨 txt 한 파일 -> [(cls, cx, cy, w, h)...]
    '''
    boxes = []                                                          # 결과를 담을 리스트
    for line in Path(path).read_text(encoding = "utf-8").splitlines():        # 파일을 줄 단위로 순회
        parts = line.split()                                       # 공백 기준을 분리
        if len(parts) != 5:                                                   # 값이 5개가 아닌줄은 건너뜀
            continue
        cls, cx, cy, w, h = parts                    # 클래스, 중심x, 중심y, 폭 높이
        boxes.append((int(cls), float(cx), float(cy), float(w), float(h)))    # 숫자로 변환해 저장
    return boxes                                                              # 박스 목록 반환