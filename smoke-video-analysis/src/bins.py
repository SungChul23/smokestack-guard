'''
- 박스 넓이 비율 -> 크기 구간 이름 (SAM 2 시험의 샘플링, 검수 집계에 공통으로 사용)
- 마스크 품질은 연기 크기에 따라 크게 다름
- 전체 평균만 보면 작은 연기의 실패가 큰 연기의 성공에 가려지므로, 구간을 한 곳에서 정해 모든 단계가 같은 경계를 사용하게 함
'''

# (이름, 하한 포함, 상한 미포함). small < 0.01 <= medium < 0.10 <= large
BINS = (
    ("small", 0.0, 0.01),
    ("medium", 0.01, 0.10),
    ("large", 0.10, float("inf"))   # 상한 없음
)

BIN_NAMES = tuple(name for name, _, _ in BINS)  # 이름만 순서대로 (small, medium, large)

def bin_of(ratio):
    '''
        넓이 비율 (0~1) -> "small" / "medium" / "large
    '''
    if ratio < 0:
        raise ValueError(f"넓이 비율은 음수일 수 없음: {ratio}")
    for name, lo, hi in BINS:
        if lo <= ratio < hi:
            return name
