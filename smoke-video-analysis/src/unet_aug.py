'''
- U-NET 학습 증강: S07과 같은 값, 같은 방식으로 이미지와 마스크를 함께 바꿈
- 순서: mosaic -> 크기, 이동 -> HSV 색 -> 좌우 뒤집기
- 무작위 값은 yolo_augment가 정해 넘겨, 나머지 함수는 같은 입력이면 같은 출력
'''
import cv2
import numpy as np

PAD = 114

def mosaic4(items, w, h, center):
    '''
        itmes: [(img, mask)] 4개, 각각 (h, w) -> (2h, 2w) 캔버스 이미지와 마스크
        center: (xc, yc) 네 장이 만나는 점: 왼쪽 위, 오른쪽 위, 왼쪽 아래, 오른쪽 아래 순서로 붙임
    '''
    xc, yc = int(center[0]), int(center[1])
    img4 = np.full((2 * h, 2 * w, 3), PAD, dtype = np.uint8)
    mask4 = np.zeros((2 * h, 2 * w), dtype = np.uint8)
    for k, (img, mask) in enumerate(items):
        # a: 캔버스에 붙일 영역, b: 원본에서 잘라 올 영역
        if k == 0:
            x1a, y1a, x2a, y2a = max(xc - w, 0), max(yc -h, 0), xc, yc
            x1b, y1b, x2b, y2b = w - (x2a - x1a), h - (y2a - y1a), w, h
        elif k == 1:
            x1a, y1a, x2a, y2a = xc, max(yc - h, 0), min(xc + w, 2 * w), yc
            x1b, y1b, x2b, y2b = 0, h - (y2a - y1a), x2a - x1a, h
        elif k == 2:
            x1a, y1a, x2a, y2a = max(xc - w, 0), yc, xc, min(yc + h, 2 * h)
            x1b, y1b, x2b, y2b = w - (x2a - x1a), 0, w, y2a - y1a
        else:
            x1a, y1a, x2a, y2a = xc, yc, min(xc + w, 2 * w), min(yc + h, 2 * h)
            x1b, y1b, x2b, y2b = 0, 0, x2a - x1a, y2a - y1a
        img4[y1a:y2a, x1a:x2a] = img[y1b:y2b, x1b:x2b]
        mask4[y1a:y2a, x1a:x2a] = mask[y1b:y2b, x1b:x2b]
    return img4, mask4

def scale_shift(img, mask, out_w, out_h, scale, tx ,ty):
    '''
        입력 가운데를 기준으로 scale배 하고, 출력 가운데에서 (tx, ty) 픽셀만큼 옮겨 (out_h, out_w)로
        입력이 출력보다 크면 mosaic 캔버스 가운데 부분을 잘라내는 효과
    '''
    h, w = mask.shape
    M = np.array([[scale, 0, out_w / 2 + tx - scale * w / 2],
                  [0, scale, out_h / 2 + ty - scale * h / 2]], dtype = np.float32)
    img2 = cv2.warpAffine(img, M, (out_w, out_h), flags = cv2.INTER_LINEAR, borderValue = (PAD, PAD, PAD))
    mask2 = cv2.warpAffine(mask, M, (out_w, out_h), flags = cv2.INTER_NEAREST, borderValue = 0)
    return img2, mask2

def hsv(img, dh, ds, dv):
    '''
        Ultralytics RandomHSV와 같음
    '''
    x = np.arange(256, dtype = np.float32)
    lut_h = ((x + dh * 180) % 180).astype(np.uint8)
    lut_s = np.clip(x * (1 + ds), 0, 255).astype(np.uint8)
    lut_v = np.clip(x * (1 + dv), 0, 255).astype(np.uint8)
    lut_s[0] = 0
    lut = np.stack((lut_h, lut_s, lut_v), -1).reshape(1, 256, 3)
    return cv2.cvtColor(cv2.LUT(cv2.cvtColor(img, cv2.COLOR_BGR2HSV), lut), cv2.COLOR_HSV2BGR)

def yolo_augment(items, w, h, rng, use_mosaic, scale = 0.5, translate = 0.1, hsv_gain = (0.015, 0.7, 0.4), fliplr = 0.5):
    '''
        items: mosaic이면 (img, mask) 4개, 아니면 1개
        rng: random 모듈 또는 random.Random
        값은 S07 args.yaml과 같음
    '''
    if use_mosaic:
        img, mask = mosaic4(items, w, h, center = (rng.uniform(0.5, 1.5) * w, rng.uniform(0.5, 1.5) * h))
    else:
        img, mask = items[0]
    s = rng.uniform(1 - scale, 1 + scale)                                     
    tx, ty = rng.uniform(-translate, translate) * w, rng.uniform(-translate, translate) * h
    img, mask = scale_shift(img, mask, w, h, s, tx, ty)
    img = hsv(img, *(rng.uniform(-1, 1) * g for g in hsv_gain))
    if rng.random() < fliplr:                                                      
        img, mask = img[:, ::-1], mask[:, ::-1]
    return np.ascontiguousarray(img), np.ascontiguousarray(mask)