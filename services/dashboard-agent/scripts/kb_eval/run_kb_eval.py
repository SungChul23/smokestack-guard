"""지식 기반 검색 품질 평가(생성 모델 호출 없음, Retrieve만).

질문 CSV(questions.csv)를 순서대로 지식 기반에 검색해 결과 조각(문서·점수·본문)을 JSONL로 저장하고, 정답 문서·키워드가 몇 위에 나오는지 센다.
한 번 받아 두면 `--from-jsonl`로 다시 호출하지 않고 순위 조정 같은 후처리를 얼마든지 시험할 수 있다.

  PYTHONPATH=. python scripts/kb_eval/run_kb_eval.py --estimate                 # 호출 수·예상 비용만(호출 없음)
  PYTHONPATH=. python scripts/kb_eval/run_kb_eval.py --cap 220                  # 검색 실행(호출 수 상한을 둔다)
  PYTHONPATH=. python scripts/kb_eval/run_kb_eval.py --from-jsonl results/kb_xxx.jsonl   # 저장 결과로 지표·후처리만

비용: Retrieve 자체는 요청 요금이 없고 질의 임베딩(Titan V2)만 든다. 단가는 기억한 값(추정)이며 실제 청구는 Cost Explorer에서 확인한다.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

KB_ID = "Z5RX9Q5QVA"
REGION = "ap-northeast-2"
HERE = Path(__file__).parent
FILTER = {"equals": {"key": "effective_status", "value": "현행"}}  # 서버(app/docs_search.py)와 같은 필터
TITAN_PER_1K = 0.00002  # USD / 1K 입력 토큰(추정)
Q_TOKENS = 40  # 질문 하나의 임베딩 토큰(여유를 둔 값)


def doc_key(name: str) -> str:
    n = name or ""
    if "대기환경보전법" in n and "시행령" in n:
        return "령"
    if "대기환경보전법" in n and "시행규칙" in n:
        return "규"
    if n == "대기환경보전법":
        return "법"
    if "시험" in n and "시행규칙" in n:
        return "시규"
    if "시험" in n and "시행령" in n:
        return "시령"
    if "환경분야 시험" in n:
        return "시법"
    if "관제센터의 기능" in n:
        return "관제"
    if "사물인터넷" in n:
        return "IoT"
    if "형식승인" in n:
        return "정도"
    if "전산기록" in n:
        return "전산"
    if "사무처리" in n:
        return "사무"
    if "산정지수" in n or "가격변동지수" in n:
        return "지수"
    return "기타:" + n[:20]


def load_questions(path: Path, only: str = "") -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["docs"] = [x for x in r["gold_docs"].split("|") if x]
        r["kws"] = [x for x in r["gold_keywords"].split("|") if x]
    return [r for r in rows if not only or r["group"] in only.split(",")]


def estimate(n_q: int, modes: list[str]) -> str:
    calls = n_q * len(modes)
    hi = calls * Q_TOKENS / 1000 * TITAN_PER_1K
    return f"질문 {n_q}개 × 방식 {len(modes)}개 = Retrieve {calls}회 · 예상 비용 최소 $0 ~ 최대 ${hi:.5f} (질문당 {Q_TOKENS}토큰 × $0.00002/1K, 단가는 추정). 생성 모델 호출 없음"


def retrieve(client, q: str, mode: str, top: int) -> list[dict]:
    r = client.retrieve(
        knowledgeBaseId=KB_ID,
        retrievalQuery={"text": q},
        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": top, "overrideSearchType": mode, "filter": FILTER}},
    )
    out = []
    for x in r["retrievalResults"]:
        m = x.get("metadata") or {}
        name = m.get("law_name") or m.get("title_ko") or ""
        out.append({"law": name, "key": doc_key(name), "score": round(x.get("score", 0), 4), "part": m.get("part"), "text": x["content"]["text"][:1500]})
    return out


def ranks(q: dict, results: list[dict]) -> tuple[int | None, int | None]:
    """(문서가 맞는 첫 순위, 문서와 키워드가 다 맞는 첫 순위)."""
    doc = kw = None
    for i, x in enumerate(results, 1):
        if x["key"] in q["docs"]:
            doc = doc or i
            if not q["kws"] or any(k in x["text"] for k in q["kws"]):
                kw = kw or i
                break
    return doc, kw


def stat(rs: list[int | None]) -> str:
    n = len(rs)
    if not n:
        return "-"
    r = lambda k: 100 * sum(1 for x in rs if x and x <= k) / n  # noqa: E731
    mrr = sum(1 / x for x in rs if x) / n
    return f"R@1 {r(1):.0f}% R@3 {r(3):.0f}% R@5 {r(5):.0f}% R@10 {r(10):.0f}% MRR {mrr:.3f} (n={n})"


def report(questions: list[dict], recs: dict[tuple[str, str], list[dict]], modes: list[str]) -> None:
    scored = [q for q in questions if q["docs"]]
    for mode in modes:
        print(f"\n== {mode}")
        by_group: dict[str, list] = defaultdict(list)
        docs_r, kw_r = [], []
        for q in scored:
            res = recs.get((q["id"], mode))
            if res is None:
                continue
            d, k = ranks(q, res)
            docs_r.append(d)
            kw_r.append(k)
            by_group[q["group"]].append((d, k))
        print("  문서 기준 :", stat(docs_r))
        print("  문서+키워드:", stat(kw_r))
        for g, v in by_group.items():
            print(f"    {g:6} 문서 {stat([a for a, _ in v])}")
        outs = [q for q in questions if not q["docs"]]
        if outs:
            tops = [recs[(q["id"], mode)][0]["score"] for q in outs if recs.get((q["id"], mode))]
            if tops:
                print(f"  범위 밖 {len(tops)}개: 1위 점수 평균 {sum(tops) / len(tops):.3f} (정상 질문 1위 점수 평균은 아래)")
        norm = [recs[(q["id"], mode)][0]["score"] for q in scored if recs.get((q["id"], mode))]
        if norm:
            print(f"  정상 질문 1위 점수 평균 {sum(norm) / len(norm):.3f}")
    # 방식 비교: 한쪽만 찾은 질문
    if len(modes) == 2:
        a, b = modes
        only_a = [q["id"] for q in scored if (ranks(q, recs.get((q["id"], a), []))[0] or 99) < (ranks(q, recs.get((q["id"], b), []))[0] or 99)]
        only_b = [q["id"] for q in scored if (ranks(q, recs.get((q["id"], b), []))[0] or 99) < (ranks(q, recs.get((q["id"], a), []))[0] or 99)]
        print(f"\n문서 순위가 {a}가 더 앞: {len(only_a)}개 · {b}가 더 앞: {len(only_b)}개")


# ── 후처리 실험(저장된 결과만 쓴다 · 호출 없음) ───────────────────────────
def bigrams(s: str) -> set[str]:
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", s)
    return {t[i : i + 2] for i in range(len(t) - 1)}


def lexical_rerank(q: dict, results: list[dict], w: float, k: int = 60) -> list[dict]:
    qb = bigrams(q["question"])
    if not qb:
        return results
    scored = []
    for i, x in enumerate(results, 1):
        ov = len(qb & bigrams(x["text"])) / len(qb)
        scored.append((1 / (k + i) + w * ov / (k + 1), x))
    return [x for _, x in sorted(scored, key=lambda t: -t[0])]


def diversify(results: list[dict], per_key: int) -> list[dict]:
    """같은 문서 조각이 상위를 독점하지 못하게 문서(키)별로 앞에서 per_key개까지만 먼저 보여 주고 나머지는 뒤로 보낸다."""
    seen: dict[str, int] = defaultdict(int)
    front, back = [], []
    for x in results:
        seen[x["key"]] += 1
        (front if seen[x["key"]] <= per_key else back).append(x)
    return front + back


def experiments(questions: list[dict], recs: dict, mode: str) -> None:
    scored = [q for q in questions if q["docs"] and recs.get((q["id"], mode))]
    print(f"\n== 후처리 실험({mode} 결과 기준, 호출 없음)")
    base = [ranks(q, recs[(q["id"], mode)])[0] for q in scored]
    print("  기준(그대로)            :", stat(base))
    for w in (0.5, 1, 2, 4):
        rs = [ranks(q, lexical_rerank(q, recs[(q["id"], mode)], w))[0] for q in scored]
        print(f"  글자쌍 겹침 재순위 w={w:<3}:", stat(rs))
    for n in (1, 2, 3):
        rs = [ranks(q, diversify(recs[(q["id"], mode)], n))[0] for q in scored]
        print(f"  문서별 {n}개씩 먼저       :", stat(rs))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(HERE / "questions.csv"))
    ap.add_argument("--modes", default="HYBRID,SEMANTIC")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--cap", type=int, default=250, help="Retrieve 호출 수 상한")
    ap.add_argument("--only", default="", help="그룹만(직접,상황,용어,표,이전세트,범위밖)")
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--from-jsonl", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    modes = a.modes.split(",")
    questions = load_questions(Path(a.csv), a.only)
    if a.estimate:
        print(estimate(len(questions), modes))
        return

    recs: dict[tuple[str, str], list[dict]] = {}
    path = Path(a.from_jsonl or a.out or HERE / "results" / f"kb_{time.strftime('%Y%m%d_%H%M%S')}.jsonl")
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            recs[(r["id"], r["mode"])] = r["results"]
    if not a.from_jsonl:
        import boto3
        from botocore.config import Config

        client = boto3.client("bedrock-agent-runtime", region_name=REGION, config=Config(read_timeout=30, retries={"max_attempts": 2}))
        path.parent.mkdir(parents=True, exist_ok=True)
        calls = 0
        with open(path, "a", encoding="utf-8") as f:
            for q in questions:
                for mode in modes:
                    if (q["id"], mode) in recs:
                        continue
                    if calls >= a.cap:
                        print(f"호출 상한 {a.cap}회에서 멈춤(이어서 하려면 --out {path} 로 다시 실행)")
                        break
                    res = retrieve(client, q["question"], mode, a.top)
                    calls += 1
                    recs[(q["id"], mode)] = res
                    f.write(json.dumps({"id": q["id"], "mode": mode, "q": q["question"], "results": res}, ensure_ascii=False) + chr(10))
                    f.flush()
                else:
                    continue
                break
        print(f"Retrieve {calls}회 · 저장 {path}")
    report(questions, recs, modes)
    experiments(questions, recs, modes[0])


if __name__ == "__main__":
    main()
