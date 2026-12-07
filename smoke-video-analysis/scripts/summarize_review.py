'''
- SAM 2 마스크 검수 집계 (T039): review.csv에서 크기 구간별 ok/maybe/fail 개수와 비율, 실패 유형 개수를 출력
- 딥러닝에서 왜 필요한가: 자동으로 만든 마스크를 학습 정답으로 쓸지는 "얼마나 쓸 만한가"를 숫자로 정해 둔
  기준(판단 메모 4절)에 대입해야 결정할 수 있다
'''
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.review_summary import summarize

def parse_args():
    ap = argparse.ArgumentParser(description = "SAM 2 마스크 검수 결과 집계")
    ap.add_argument("--review", default = "data/sam2_out/review/review.csv", help = "검수 기록 CSV")
    return ap.parse_args()

def resolve(path_str):
    p = Path(path_str)
    return p if p.is_absolute() else ROOT / p

def pct(x):
    return "-" if x is None else f"{x:.1%}"     # 빈 구간은 "-"

def main():
    a = parse_args()
    with open(resolve(a.review), encoding = "utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    s = summarize(rows)

    print(f"{'구간':<8}{'박스':>6}{'ok':>6}{'maybe':>7}{'fail':>6}{'ok 비율':>10}")
    for name, c in s.items():
        print(f"{name:<8}{c['n']:>6}{c['ok']:>6}{c['maybe']:>7}{c['fail']:>6}{pct(c['ok_ratio']):>10}")

    types = Counter(r["fail_type"] for r in rows if r["verdict"] != "ok" and r["fail_type"])
    print("\nmaybe·fail의 실패 유형:")
    for t, n in types.most_common():
        print(f"  {t}: {n}")
    flame = sum(1 for r in rows if r["verdict"] != "ok" and "불꽃" in r["note"])
    print(f"  (그중 note에 '불꽃'이 있는 박스: {flame})")

if __name__ == "__main__":
    main()