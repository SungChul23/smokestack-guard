import random

FORBIDDEN = ("test", )      # 오경보 측정에 쓸 분할이라 학습, 검증에 사용하지 않음

# D-Fire 분할 기록에서 연기 없는 이미지를 시드로 고정해 뽑음
def sample_negatives(rows, split, n, seed = 0):
    if split in FORBIDDEN:
        raise ValueError(f"{split} 분할은 평가용이라 뽑기 불가능")
    pool = sorted(r["stem"] for r in rows if r["assigned"] == split and r["kind"] == "empty")
    if n > len(pool):
        raise ValueError(f"{split}의 연기 없는 이미지는 {len(pool)}장인데 {n}장을 요청함")
    return sorted(random.Random(seed).sample(pool, n))

# 평가용: 한 분할의 연기 없느 이미지를 빠짐없이 모두 (오경보 측정은 뽑지 않고 전부씀)
def all_negatives(rows, split):
    return sorted(r["stem"] for r in rows if r["assigned"] == split and r["kind"] == "empty")
 