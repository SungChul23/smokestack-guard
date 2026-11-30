import random
import re

# 파일명에서 촬영 날짜
def day_of(name):
    m = re.search(r"__(\d{4}-\d{2}-\d{2})T", name)
    if not m:
        raise ValueError(f"파일명에서 날짜를 찾지 못했다: {name}")
    return m.group(1)

# 날짜 단위로 학습/검증을 나눔
def split_by_day(names, val_ratio, seed = 0):
    by_day = {}
    for n in names:
        by_day.setdefault(day_of(n), []).append(n)
    days = sorted(by_day)
    if len(days) < 2:
        raise ValueError("날짜가 1개뿐이라 학습/검증을 나눌 수 없음")
    random.Random(seed).shuffle(days)
    target = val_ratio * len(names)
    val_days, count = [], 0
    for d in days[:-1]:
        if count >= target:
            break
        val_days.append(d)
        count += len(by_day[d])
    val = sorted(n for d in val_days for n in by_day[d])
    train = sorted(n for d in days if d not in val_days for n in by_day[d])
    return train, val