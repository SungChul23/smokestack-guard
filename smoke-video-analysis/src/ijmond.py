'''
- IJmond 정답 마스크 다루기: 이진화, 옅은 연기 비율, 욎버 박스, 크롭 파일의 원본 이름
- IJmond 정답은 255, 155 두 값.
- SAM 2 마스크는 0/1 하나뿐이라 비교하려면 둘을 합쳐야 함
- 옅은 연기 비율은 IoU가 낮을 때 원래 경계가 애매한 연기였느지 설명할 때 사용
'''
import re
import numpy as np
from pathlib import Path

def _gray(mask):
    '''
        3채널 PNG면 첫 채널만 사용
    '''
    m = np.array(mask)
    return m[..., 0] if m.ndim == 3 else m

def binarize(mask):
    '''
        정답 마스크 -> 연기 여부
    '''
    return _gray(mask) > 0

def low_opacity_share(mask):
    '''
        연기 픽셀 중 옅은 연기의 비율. 연기가 없으면 0
    '''
    m = _gray(mask)
    smoke = (m > 0).sum()
    return float((m == 155).sum() / smoke) if smoke else 0.0

def bbox_of(binary):
    '''
        이진 마스크 -> 외접 박스, 끝은 미포함(+1), 비어있으면 None
    '''
    ys, xs = np.nonzero(binary)
    if len(xs) == 0:
        return None
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)

def source_of(name):
    '''
        파일 이름 -> 원본 식별자
        같은 원본의 크롭끼리의 같은 값
    '''
    return re.sub(r"_crop_\d+$", "", Path(name).stem)

def pick_crops(names, cap, seed = 0):
    '''
        연기 있는 크롭 ㄷ이름들 -> 원본마다 한 장, 카메라마다 최대 cap장
        같은 원본의 크롭은 거의 같은 장면이라 한 장만, 카메라별 상한은 kooks_2 쏠림을 막기 위함
        입력 순서와 상관없이 seed가 같으면 결과가 같음
    '''
    import random
    from src.ijmond_eval import camera_of
    rng = random.Random(seed)
    by_src = {}
    for n in sorted(names):
        by_src.setdefault(source_of(n), []).append(n)
    by_cam = {}
    for src in sorted(by_src):
        one = rng.choice(by_src[src])
        by_cam.setdefault(camera_of(one), []).append(one)
    picked = []
    for cam in sorted(by_cam):
        items = by_cam[cam]
        picked += items if len(items) <= cap else rng.sample(items, cap)
    return sorted(picked)