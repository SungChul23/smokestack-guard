"""로컬 브릿지 Haiku가 틀린 문항을 '어려운 문항 세트'로 기록한다(12-02 결정: 실제 Bedrock Haiku는 이 평가에 쓰지 않는다).

  python scripts/eval_toolcall/record_failures.py --cases generated/g1_s0.json,generated/g1_s1.json --results a.json,b.json --label g1

- 결과 파일(run_eval --out)에서 틀린 문항을 찾아, 문항 정의(--cases)와 합쳐 hard/bridge_fail.json 에 쌓는다. 같은 질문은 한 번만 두고 실패 횟수를 센다.
- 각 기록: 문항 + meta {label, why, got(모델이 낸 호출), count, triage}. triage는 사람이 본 뒤 채운다:
    unreviewed → 'model'(모델이 틀림: 구조 문제 후보) · 'key'(정답표가 틀림: 문항 고침) · 'policy'(정책 결정 필요) · 'ambiguous'(질문이 모호)
- 다시 돌리기: run_eval.py --set gen --cases-file scripts/eval_toolcall/hard/bridge_fail.json --bridge … (meta는 무시된다)
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

HARD = Path(__file__).parent / "hard" / "bridge_fail.json"


def load(path: str) -> list:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", required=True, help="문항 JSON들(쉼표)")
    ap.add_argument("--results", required=True, help="run_eval --out 결과 JSON들(쉼표)")
    ap.add_argument("--label", required=True, help="이 묶음 이름(예: g1)")
    a = ap.parse_args()

    by_q = {}
    for p in a.cases.split(","):
        for c in load(p):
            by_q[c["q"]] = c
    hard = {h["q"]: h for h in (load(str(HARD)) if HARD.exists() else [])}

    tot = fail = 0
    why_count: Counter = Counter()
    for p in a.results.split(","):
        d = load(p)
        rows = d["rows"] if isinstance(d, dict) else d
        for r in rows:
            tot += 1
            if r["ok"]:
                continue
            fail += 1
            why_count[r["why"]] += 1
            c = by_q.get(r["q"])
            if c is None:
                continue
            entry = hard.get(r["q"]) or {**c, "meta": {"label": a.label, "count": 0, "triage": "unreviewed"}}
            m = entry["meta"]
            m["count"] += 1
            m["why"] = r["why"]
            m["got"] = [{"tool": x["tool"], "args": x["args"]} for x in r.get("calls", [])]
            m["got_text"] = (r.get("text") or "")[:120]
            hard[r["q"]] = entry
    HARD.parent.mkdir(parents=True, exist_ok=True)
    HARD.write_text(json.dumps(list(hard.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.label}: {tot}문항 중 실패 {fail} · 기록 총 {len(hard)}개 → {HARD}")
    for k, v in why_count.most_common():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
