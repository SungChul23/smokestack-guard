"""phen_cases.py 세트의 결과를 '무엇을 골랐는가'로 분류해 기준선과 후보를 나란히 보여 준다.

  python scripts/eval_toolcall/phen_report.py --cases generated/phen.json --base base.json [--cand cand.json]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def classify(kind: str, case: dict, row: dict) -> str:
    calls = row.get("calls") or []
    data = [c for c in calls if c["tool"] != "request_form"]
    if not calls:
        return "글만(도구 없음)"
    if not data:
        return "폼"
    if kind == "ref":
        c = data[0]["args"]
        name = str(c.get("name") or "")
        if "화성" in name:
            return "직전 대화"
        if c.get("scope") == "stack_selected" or "S-OIL" in name.replace(" ", "") or "온산" in name:
            return "화면 선택"
        return "그 밖"
    if kind == "pct":
        att = [c["args"] for c in data if c["tool"] == "attention"]
        if not att:
            return "그 밖(attention 아님)"
        conds = {a.get("condition", "exceed") for a in att}
        n = case["meta"]["n"]
        near_ok = any(a.get("condition") == "near" and a.get("threshold") == n for a in att)
        if "near" in conds and "exceed" in conds:
            return "둘 다(near+exceed)" + ("" if near_ok else "·threshold 다름")
        if "near" in conds:
            return "near만" + ("" if near_ok else "·threshold 다름")
        return "exceed만"
    if kind == "scope":
        c = data[0]["args"]
        sc = c.get("scope") or "(기본)"
        name = str(c.get("name") or "")
        if sc in ("stack_selected", "site_selected") or "S-OIL" in name.replace(" ", ""):
            return "화면 선택"
        if sc in ("national", "(기본)"):
            return "전국"
        return f"그 밖({sc})"
    return "?"


def load(path: str, cases: dict) -> dict:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = d["rows"] if isinstance(d, dict) else d
    out = defaultdict(Counter)
    for r in rows:
        c = cases.get(r["q"] + "|" + json.dumps(r.get("id")))  # 질문 문장이 겹쳐도 id로 구분
        c = c or next((x for x in cases.values() if x["id"] == r["id"]), None)
        if not c:
            continue
        out[(c["meta"]["kind"], c["group"], c["meta"].get("word", ""))][classify(c["meta"]["kind"], c, r)] += 1
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--cand", default="")
    a = ap.parse_args()
    cases = {c["q"] + "|" + json.dumps(c["id"]): c for c in json.loads(Path(a.cases).read_text(encoding="utf-8"))}
    base = load(a.base, cases)
    cand = load(a.cand, cases) if a.cand else {}
    for key in sorted(set(base) | set(cand)):
        print(f"\n[{key[0]}] {key[1]} {key[2]}")
        print("  기준선:", dict(base.get(key, {})))
        if cand:
            print("  후보  :", dict(cand.get(key, {})))


if __name__ == "__main__":
    main()
