import argparse
import csv
import random
import shutil
from pathlib import Path

SMOKE, FIRE = 0, 1              # D-Fire 클래스 번호에 이름을 붙임 (read 결과에서 연기, 불꽃 구분) 
BINS = [    # 연기 박스 면적 비율 구간 정의 (이름, 하한, 상한)
    ("small", 0.00, 0.01),                  # 이미지의 1% 미만
    ("medium", 0.01, 0.10),                 # 1~10%
    ("large", 0.10, 1.01)                   # 10% 이상
]
QUOTA = {"small": 35, "medium": 35, "large": 30}    # 구간별 목표 장수 (부족분 채우기 용도)
SPECIAL = {"fire": 5, "multi": 5}                   # 구간마다 먼저 확보할 어려운 경우 장수

# YOLO 라벨 txt 한 파일을 읽어 박스 리스트로 변환
def read_label(path):
    '''
        YOLO txt 한 파일 -> [(cls, cx, cy, w, h), ...]
    '''
    boxes = []                                                                    # 결과를 담을 리스트
    for line in path.read_text(encoding = "utf-8").splitlines():                         # 파일 전체를 줄 단위로 순회
        p = line.split()                                                           # 공백 기준으로 값 분리
        if len(p) != 5:                                                                 # 값이 5개가 아닌 줄을 걸러냄 (빈 줄, 깨진 줄)
            continue                                                                    # 걸러낸 줄 건너 뜀
        boxes.append((int(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4])))   # (클래스, 중심x, 중심y, 폭, 높이)를 숫자로 변환해 저장
    return boxes                                                                        # boxes 리스트 반환

# 면적 비율 -> 구간 이름 (구간 판정)
def bin_of(area):
    for name, lo, hi in BINS:       # 구간을 차례대로 확인
        if lo <= area < hi:         # 면적이 [하한, 상한)에 들어가는지 검사
            return name             # 구간 이름 반환

# D-Fire 전체를 훑어 '연기 박스가 있는 이미지'의 정보를 모음
def scan(root):
    '''
        연기 박스가 있는 이미지만 모아 이미지별 정보를 만듬
    ''' 
    recs = []                                                   # 이미지별 정보를 담을 리스트
    for split in ("train", "test"):                                   # 두 분할을 모두 순회
        for lp in sorted((root / split / "labels").glob("*.txt")):    # 라벨 파일을 이름순으로 나열
            boxes = read_label(lp)                              # 그 라벨의 박스 읽기
            smoke = [b for b in boxes if b[0] == SMOKE]         # 클래스 0(연기) 박스만 남김 (불꽃 박스 제외)
            if not smoke:                                             # 연기 박스가 하나도 없으면
                continue                                              # 건너뜀
            img = root / split / "images" / (lp.stem + ".jpg")   # 라벨에 대응하는 이미지 경로 생성
            if not img.exists():                                      # 이미지 파일이 실제로 있는지 확인
                continue                                              
            max_area = max(b[3] * b[4] for b in smoke)           # 연기 박스 중 가장 큰 면적 비율
            recs.append({                                             # 이미지 정보를 딕셔너리로 저장
                "split": split,                                       # 어느 분할인지
                "stem": lp.stem,                                      # 어떤 파일명인지
                "img": img,                                           # 원본 이미지 경로
                "lab": lp,                                            # 원본 라벨 경로
                "n_smoke":len(smoke),                                 # 연기 박스 개수
                "has_fire": any(b[0] == FIRE for b in boxes),         # 불꽃 박스가 하나라도 있는지
                "max_area": max_area,                                 # 가장 큰 연기 박스 면적
                "bin": bin_of(max_area)                               # 구간 이름
            })
    return recs                                                       # 후보 목록 반환

# 구간별 목표 장수만큼, 어려운 경우를 먼저 확보 (구간별 샘플링)
def select(recs, rng):
    chosen = []                                                                 # 최종 선택 목록 
    for name, _, _ in BINS:                                                           # 구간마다 따로 반복
        pool = [r for r in recs if r["bin"] == name]                            # 이 구간의 후보만 추림
        picked, seen = [], set()                                            # picked: 이 구간에서 뽑은 것, seen: 이미 뽑은 이미지
        def take(cands, k):                                                           # 후보 중 k장을 무작위로 뽑기
            cands = [r for r in cands if (r["split"], r["stem"]) not in seen]   # 이미 뽑은건 제외
            for r in rng.sample(cands, min(k, len(cands))):                           # k장 (후보가 모자라면 있는 만큼)무작위 추출
                picked.append(r)                                                      # 뽑은 것을 구간 목록에 추가
                seen.add((r["split"], r["stem"]))                                     # 뽑은 것으로 표시

        take([r for r in pool if r["has_fire"]], SPECIAL["fire"])                     # 불꽃 동반 이미지를 먼저 확보 (SAM2가 불꽃과 햇갈리는지 확인)
        take([r for r in pool if r["n_smoke"] >= 2], SPECIAL["multi"])                # 박스 2개 이상 이미지를 확보 (박스가 여럿일 때 동작 확인)
        take(pool, QUOTA[name] - len(picked))                                         # 목표 장수에서 이미 뽑은 만큼 빼고 나머지를 무작위로 채움
        chosen.extend(picked)                                                         # 이 구간 결과를 전체 목록에 합침
    return chosen                                                                     # 100장 목록 반환

# 뽑힌 샘플을 폴더로 복사하고 목록 CSV작성 (복사, 목록 CSV)
def export(chosen, out):
    (out / "images").mkdir(parents = True, exist_ok = True)                                                                # 이미지 저장 폴더 생성 (있으면 그대로)
    (out / "labels").mkdir(parents = True, exist_ok = True)                                                                # 라벨 저장 폴더 생성 (있으면 그대로)
    with open(out / "sample_list.csv", "w", newline = "", encoding = "utf-8-sig") as f:                                    # CSV열기 (빈 줄 방지, 엑셀 한글 깨짐 방지)
        w = csv.writer(f)                                                                                          # CSV 쓰기 도구
        w.writerow(["file", "split", "n_smoke_boxes", "max_box_area_ratio", "bin", "has_fire"])                            # 헤더 줄
        for r in chosen:                                                                                                   # 뽑힌 100장을 하나씩 처리
            name = f"{r['split']}__{r['stem']}"                                                                       # 새 파일명 
            shutil.copy2(r["img"], out / "images" / (name + ".jpg"))                                                       # 이미지 복사
            shutil.copy2(r["lab"], out / "labels" / (name + ".txt"))                                                       # 라벨 수정 없이 복사
            w.writerow([name + ".jpg", r["split"], r["n_smoke"], f"{r['max_area']:.5f}", r["bin"], int(r["has_fire"])])    # 이미지 정보를 CSV 한 줄로 기록

# 전체 흐름을 순서대로 실행
def main():
    ap = argparse.ArgumentParser()                                                          # 인자 해석기 생성
    ap.add_argument("--root", required = True, help = "D-Fire 폴더 (train/, test/ 포함)")    # 입력 데이터 위치
    ap.add_argument("--out", required = True, help = "샘플 저장 폴더")                       # 출력 위치 
    ap.add_argument("--seed", type = int, default = 42)                                     # 난수 시작값 (기본 42) 
    a = ap.parse_args()                                                          # 실제 명령줄 값을 읽어 a.root, a.out, a.seed에 담음
    recs = scan(Path(a.root))                                                         # 후보 목록 만들기
    print("후보 (연기 박스가 있는 이미지):", len(recs))                                      # 후보 수 확인
    for name, _, _ in BINS:                                                                 # 구간별 후보 수 출력
        print(f" {name}: 후보 {sum(r['bin'] == name for r in recs)}")                       
    chosen = select(recs, random.Random(a.seed))                                      # seed로 난수기를 만들어 샘플 선택
    export(chosen, Path(a.out))                                                             # 복사, CSV 기록
    print("\n선택 결과: ", len(chosen), "장")                                               # 선택 수 확인 
    for name, _, _ in BINS:                                                                 # 구간별 결과 요약
        c = [r for r in chosen if r["bin"] == name]                                   # 이 구간에서 뽑힌 것
        print(f" {name}: {len(c)}장 (불꽃 동반 {sum(r['has_fire'] for r in c)})"            
              f"박스 2개 이상 {sum(r['n_smoke'] >= 2 for r in c)}")
    print("저장: ", Path(a.out).resolve())                                                  # 저장 위치 출력 (절대 위치)

if __name__ == "__main__":
    main()