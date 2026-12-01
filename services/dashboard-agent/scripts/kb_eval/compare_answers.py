"""문서 검색 답을 '앞 5개 그대로' / '문서별 1개씩 먼저' / '문서별 2개씩 먼저'로 만들어 나란히 저장한다(사람이 읽고 비교).

실제 DocSearch(검색 + Haiku 요약 + 숫자·인용 확인)를 그대로 쓴다. 질문마다 검색 3회 + 요약 모델 호출 3회(비용이 든다: 실행 전에 호출 수와 비용 범위를 알리고 동의를 받는다).

  PYTHONPATH=. python scripts/kb_eval/compare_answers.py --ids B01,B03 --estimate
  PYTHONPATH=. python scripts/kb_eval/compare_answers.py --ids B01,B03,...  [--cap 30]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
VARIANTS = [("그대로", False, 1), ("문서별 1개씩", True, 1), ("문서별 2개씩", True, 2)]
# 요약 호출 한 번의 토큰 범위(서버 실측 7.5~8.5천 입력·0.5~0.7천 출력에 여유를 둔 값)과 Haiku 4.5 단가(기억한 값, 추정)
IN_LO, IN_HI, OUT_LO, OUT_HI = 6000, 10000, 400, 900
P_IN, P_OUT = 1.0, 5.0


def estimate(n_q: int) -> str:
    calls = n_q * len(VARIANTS)
    lo = calls * (IN_LO * P_IN + OUT_LO * P_OUT) / 1e6
    hi = calls * (IN_HI * P_IN + OUT_HI * P_OUT) / 1e6
    return f"질문 {n_q}개 × 방식 {len(VARIANTS)}개 = 요약 모델 호출 {calls}회 + Retrieve {calls}회 · 예상 비용 최소 ${lo:.2f} ~ 최대 ${hi:.2f} (호출당 입력 {IN_LO:,}~{IN_HI:,}·출력 {OUT_LO}~{OUT_HI}토큰, 입력 $1/M·출력 $5/M은 기억한 단가라 추정)"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", required=True)
    ap.add_argument("--csv", default=str(HERE / "questions.csv"))
    ap.add_argument("--cap", type=int, default=30, help="요약 모델 호출 수 상한")
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--max-cost", type=float, default=0.0, help="누적 추정 비용(USD)이 넘으면 멈춘다(0이면 제한 없음)")
    a = ap.parse_args()
    sys.path.insert(0, str(HERE))
    import run_kb_eval as ev

    questions = {q["id"]: q for q in ev.load_questions(Path(a.csv))}
    ids = [i for i in a.ids.split(",") if i in questions]
    if a.estimate:
        print(estimate(len(ids)))
        return

    import boto3
    from botocore.config import Config

    import app.docs_search as ds

    cfg = Config(read_timeout=60, retries={"max_attempts": 2})
    rt = boto3.client("bedrock-agent-runtime", region_name=ev.REGION, config=cfg)
    br = boto3.client("bedrock-runtime", region_name=ev.REGION, config=cfg)
    doc = ds.DocSearch(rt, br, ev.KB_ID)
    out, calls, spent = [], 0, 0.0
    for qid in ids:
        q = questions[qid]
        rec = {"id": qid, "q": q["question"], "variants": {}}
        for name, on, per in VARIANTS:
            if calls >= a.cap:
                print("호출 상한에서 멈춤")
                break
            ds.DIVERSIFY, ds.PER_DOC = on, per
            ans = doc.search(q["question"], question=q["question"])
            calls += 1
            spent += (ans.tokens_in * P_IN + ans.tokens_out * P_OUT) / 1e6
            rec["variants"][name] = {"status": ans.status, "summary": ans.summary, "sources": [r["source"] for r in ans.rows], "tokens_in": ans.tokens_in, "tokens_out": ans.tokens_out, "ms": ans.ms}
        out.append(rec)
        if a.max_cost and spent > a.max_cost:
            print(f"⚠ 비용 상한 ${a.max_cost:.2f}을 넘어 중단(누적 추정 ${spent:.3f}, 질문 {len(out)}/{len(ids)}개)")
            break
    path = HERE / "results" / f"answers_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    tin = sum(v["tokens_in"] for r in out for v in r["variants"].values())
    tout = sum(v["tokens_out"] for r in out for v in r["variants"].values())
    print(f"요약 호출 {calls}회 · 토큰 입력 {tin:,} 출력 {tout:,} · 비용 추정 ${(tin * P_IN + tout * P_OUT) / 1e6:.3f} · 저장 {path}")


if __name__ == "__main__":
    main()
