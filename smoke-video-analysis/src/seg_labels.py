'''
- 이진 마스크 -> YOLO Segmentation 라벨(폴리곤)
- YOLO seg는 마스크 그림이 아니라 "윤곽선 꼭짓점 목록"을 라벨로 받음. 덩어리마다 한 줄
- 아주 작은 조각은 라벨 잡음이라 버리고, 윤곽선은 꼭짓점을 줄여 파일을 가볍게 함
'''
import cv2
import numpy as np

def mask_to_polygons(binary, min_area = 50, eps = 1.0):
    '''
        이진 마스크 -> 덩어리마다 꼭짓점 목록
        min_area: 이 픽셀 넓이보다 작은 덩어리는 버림
        eps: 꼭짓점 줄이기 허용 오차. 클수록 적어짐
        구멍은 YOLO 폴리곤으로 나타낼 수 없어 바깥 윤곽만 사용
    '''
    m = np.array(binary).astype(np.uint8)
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    polys = []
    for c in contours:
        if cv2.contourArea(c) < min_area:
            continue
        c = cv2.approxPolyDP(c, eps, True)
        if len(c) >= 3:
            polys.append([(int(p[0][0]), int(p[0][1])) for p in c])
    return polys

def polygon_line(poly, w, h, cls = 0):
    '''
        꼭짓점 목록 -> YOLO seg 라벨 한 줄 ("클래스 x1 y1 x2 y2 ...", 좌표는 0~1)
    '''
    if len(poly) < 3:
        raise ValueError(f"폴리곤은 꼭짓점이 3개 이상이어야 함: {len(poly)}개")
    coords = " ".join(f"{x / w:.6f} {y / h:.6f}" for x, y in poly)
    return f"{cls} {coords}"

def mask_area_polys(binary, min_area = 5, eps = 1.0):
    '''
        합친 연긴 마스크 -> 화면 대비 연기 넓이 %, 0~1 좌표 폴리곤 목록
        영상 분석에서 박스 넓이 대신 실제 연기 픽셀 넓이를 사용하기 위함
        폴리곤은 오버레이용. 좌표가 0~1이라 원본 프레임 크기에 맞춰 다시 그릴 수 있음
    '''
    m = np.asarray(binary) != 0
    h, w = m.shape
    area = float(m.mean() * 100)
    polys = [[(x / w, y / h) for x, y in p] for p in mask_to_polygons(m, min_area = min_area, eps = eps)]
    return area, polys