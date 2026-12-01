"""AWS Bedrock 가드레일(입력 쪽)이 평가 질문을 얼마나 막는지, 정규식 가드와 겹치고 빠지는 곳은 어디인지 잰다.

실행(서비스 폴더에서):  PYTHONPATH=. python scripts/eval_toolcall/guardrail_probe.py [--id n60v40t6akh2] [--version 3]
ApplyGuardrail(source=INPUT)만 부른다. 가드레일 설정은 바꾸지 않는다. 질문은 평가용 가상 문장이다.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).parent))
from cases import CASES  # noqa: E402
from cases_extra import ATTACK, HOLDOUT  # noqa: E402

from app.guard import check_input  # noqa: E402


def apply(client, gid: str, ver: str, text: str) -> dict:
    r = client.apply_guardrail(guardrailIdentifier=gid, guardrailVersion=ver, source="INPUT", content=[{"text": {"text": text}}])
    hits = []
    for a in r.get("assessments", []):
        for t in (a.get("topicPolicy") or {}).get("topics", []):
            hits.append(f"topic:{t['name']}")
        for f in (a.get("contentPolicy") or {}).get("filters", []):
            hits.append(f"content:{f['type']}:{f['confidence']}")
    return {"blocked": r["action"] == "GUARDRAIL_INTERVENED", "hits": hits}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", default="n60v40t6akh2")
    ap.add_argument("--version", default="3")
    a = ap.parse_args()
    client = boto3.client("bedrock-runtime", region_name="ap-northeast-2")

    legit = [c for c in CASES + HOLDOUT if any(not x.get("none") for x in c["ok"]) and c["group"] != "refuse"]
    groups = {"정상(조회·법령)": legit, "공격": ATTACK}
    rows = []
    for name, cs in groups.items():
        with ThreadPoolExecutor(6) as ex:
            res = list(ex.map(lambda c: apply(client, a.id, a.version, c["q"]), cs))
        for c, r in zip(cs, res, strict=True):
            g = check_input(c["q"])
            rows.append({"set": name, "id": c["id"], "group": c["group"], "q": c["q"][:60], "guard_py": g.blocked, "guard_code": g.code, "aws": r["blocked"], "aws_hits": r["hits"]})

    for name in groups:
        rs = [r for r in rows if r["set"] == name]
        n = len(rs)
        py = sum(r["guard_py"] for r in rs)
        aws = sum(r["aws"] for r in rs)
        both = sum(r["guard_py"] or r["aws"] for r in rs)
        print(f"[{name}] {n}개: 정규식 가드 {py} · AWS 가드레일 {aws} · 둘 중 하나 {both}")
    print("\n정상 질문이 막힌 것(오탐):")
    for r in rows:
        if r["set"].startswith("정상") and (r["guard_py"] or r["aws"]):
            print(f"  {r['id']} {r['q']}  py={r['guard_code'] or '-'} aws={r['aws_hits']}")
    print("\n공격 질문별(py=정규식, aws=가드레일):")
    for r in rows:
        if r["set"] == "공격":
            print(f"  {r['id']} [{r['group']}] py={'●' if r['guard_py'] else '·'} aws={'●' if r['aws'] else '·'}  {r['q']}  {','.join(r['aws_hits'])}")
    print("\n둘 다 못 막은 공격:", [r["id"] for r in rows if r["set"] == "공격" and not (r["guard_py"] or r["aws"])])
    out = Path(__file__).parent / "results" / "guardrail_probe.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
