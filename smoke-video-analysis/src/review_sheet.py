'''
- 수증기 세기용 검토 시트: 이미지를 카메라 -> 클립 -> 프레임 순서로 정렬해 번호를 붙이고, 
한 페이지에 여러 장씩 썸네일로 모아 사람이 빠르게 표시할 수 있게 함
'''
import re
from collections import Counter

STEAM_VALUES = ("Y", "N", "?")

def camera_of(name):
    '''
        파일 이름 맨 앞의 카메라 이름
    '''
    return name.split("__")[0]

def clip_of(name):
    '''
        같은 영상 클립 이름
    '''
    return name.split("_frame_")[0]

def frame_of(name):
    '''
        클립 안의 프레임 번호. 없으면 0
    '''
    m = re.search(r"_frame_(\d+)", name)
    return int(m.group(1)) if m else 0

def order(names):
    '''
        카메라 -> 클립 -> 프레임 번호 순서. 같은 클립이 한 페이지에 이어서 보이게 함
    '''
    return sorted(names, key = lambda n: (camera_of(n), clip_of(n), frame_of(n)))

def paginate(items, per_page):
    '''
        items를 per_page개씩 나눈 페이지 목록
    '''
    if per_page < 1:
        raise ValueError("per_page는 1 이상이어아 함")
    return [items[i:i + per_page] for i in range(0, len(items), per_page)]

def summarize(rows, key = "steam"):
    '''
        표시한 csv 행에서 카메라별 Y/N/? 빈칸 개수
    '''
    out = {}
    for r in rows:
        v = r.get(key, "").strip().upper()
        if v not in STEAM_VALUES:
            v = ""
        out.setdefault(r["camera"], Counter())[v] += 1
    return out