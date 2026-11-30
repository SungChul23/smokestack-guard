'''
- kooks_1을 날짜 단위로 반씩 나눠 어려운 val과 새 test를 생성
- 추론 방식(conf, 타일)이나 학습 설정(1280)을 고르려면, 고치려는 약점(다른 카메라의 작은 연기)이 val에 들어 있어야 한다.
  학습과 같은 카메라(kooks_2)로 만든 val은 이미 쉬워서 방법 간 차이를 가려내지 못한다.
'''
import argparse
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.ijmond_split import day_of, split_by_day

def parse_args():
    ap = argparse.ArgumentParser(description = "kooks_1을 val/test로 나눔")
    ap.add_argument("--data-dir", default = "data/ijmond_detect_eval", help = "prepare_ijmond_eval.py가 만든 폴더")
    ap.add_argument("--out-dir", default = None, help = "목록 저장 폴더")
    ap.add_argument("--val-ratio", type = float, default = 0.5, help = "val로 보낼 이미지 비율")
    ap.add_argument("--seed", type = int, default = 0, help = "날짜를 섞을 난수 시드")
    return ap.parse_args()

def main():
    a = parse_args()
    data = Path(a.data_dir)
    data = data if data.is_absolute() else ROOT / data
    lists = data / "lists"
    out = Path(a.out_dir) if a.out_dir else lists
    out.mkdir(parents = True, exist_ok = True)
    k1 = (lists / "kooks_1.txt").read_text(encoding = "utf-8").split()
    hg = (lists / "hoogovens_6_7.txt").read_text(encoding = "utf-8").split()
    if not k1 or not hg:
        sys.exit("[중단] kooks_1 또는 hoogovens_6_7 목록이 비어 있음")

    by_name = {Path(p).name: p for p in k1}
    test, val = split_by_day(list(by_name), a.val_ratio, a.seed)
    if {day_of(n) for n in test} & {day_of(n) for n in val}:
        sys.exit("[중단] val과 test에 같은 날짜가 있음")

    files = {
        "kooks_1_val.txt": [by_name[n] for n in val],                # 선택용 (어려운 val)
        "kooks_1_test.txt": [by_name[n] for n in test],              # kooks_1 중 시험용
        "heldout_v2.txt": [by_name[n] for n in test] + hg,           # 새 최종 시험 = kooks_1 나머지 + hoogovens 전체
    }
    for name, paths in files.items():
        (out / name).write_text("\n".join(paths) + "\n", encoding = "utf-8")                     # 한 줄에 경로 하나
        print(f"{name:18s} {len(paths):4d}장, {len({day_of(Path(p).name) for p in paths})}일")
    print(f"seed = {a.seed}, val_ratio = {a.val_ratio}, 저장: {out}")                            # 재현용으로 설정을 남김

if __name__ == "__main__":
    main()