"""조건형 법령 카드 4개(조문·용어·배출허용기준·위반처분)를 '원문을 미리 찾아 두고' 답한다(2026-12-03).

원문은 scripts/build_law_excerpts.py가 specs의 법령 파일에서 구워 둔 app/law_data/law_excerpts.json(손질 없음)이다.
- 조문·원문(law_text): '제N조', '별표 N'을 원문에서 그대로 꺼낸다. 모델 없음
- 용어(term): 정의 조항에서 뽑아 둔 뜻을 그대로 보인다. 모델 없음. 사전에 없는 말이면 None(지금처럼 문서 검색)
- 배출허용기준(limits)·위반·처분(penalty): 조건(물질·주제, 위반·차수)에 맞는 원문 조각을 코드가 고르고, 모델은 검색 없이 그 조각만 보고 답한다
  (숫자·인용 확인은 문서 검색 요약과 같다). 모델이 없으면(로컬 등) 원문 조각만 보인다
반환: ToolResult(답) · None(이 방식으로 못 함 → 호출한 쪽이 문서 검색으로) · str 없음.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.tools.core import ToolResult

DATA = Path(__file__).resolve().parents[1] / "law_data" / "law_excerpts.json"
REF = "법령 개정으로 바뀔 수 있으며, 참고용이고 법적 효력이 없습니다."
PDF_NOTE = "PDF에서 뽑은 글이라 표의 칸 정렬이 깨질 수 있습니다. 수치·단계(1차·2차…)는 공식 원문으로 확인해 주십시오."
TEXT_MAX = 3500
COLS = [{"key": "n", "label": "번호"}, {"key": "source", "label": "근거"}, {"key": "pages", "label": "쪽"}, {"key": "excerpt", "label": "원문"}]
POLLUTANT_KO = {"nox": "질소산화물", "sox": "황산화물", "dust": "먼지", "hcl": "염화수소", "hf": "불화수소", "nh3": "암모니아", "co": "일산화탄소"}
TIMES_KO = {"any": "", "1": "1차", "2": "2차", "3": "3차 이상"}
_STOP = {"경우", "위반", "처분", "어떻게", "되나", "되는", "받나", "무엇", "있나", "관련", "대한", "하면", "하는", "하지", "않은", "아니하고"}


@lru_cache(maxsize=1)
def data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _squeeze(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _row(n: int, source: str, text: str) -> dict:
    body = " ".join(text.split())
    return {"n": n, "source": source, "pages": "", "excerpt": body[:300] + ("…" if len(body) > 300 else "")}


def _fixed(title: str, text: str, rows: list[dict], notices: list[str] | None = None) -> ToolResult:
    """모델 없이 원문으로 낸 답(고정 답과 같은 모양: summary.fixed)."""
    return ToolResult("search_law", "ok", title=title, columns=COLS, rows=rows, summary={"text": text, "status": "ok", "model": None, "fixed": True, "source": "law_excerpts"}, notices=notices or [])


# ── 조문·원문 ────────────────────────────────────────────────
def parse_ref(ref: str) -> str | None:
    """'제 16 조', '16조', '별표8', '별표 1의3' → '제16조' · '별표1의3'. 못 알아보면 None."""
    s = _squeeze(ref)
    m = re.search(r"별표(\d+)(?:의(\d+))?", s)
    if m:
        return f"별표{m.group(1)}" + (f"의{m.group(2)}" if m.group(2) else "")
    m = re.search(r"제?(\d+)조(?:의(\d+))?", s)
    if m:
        return f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "")
    return None


def law_text(args: dict) -> ToolResult | None:
    law = data()["laws"].get(str(args.get("law") or ""))
    key = parse_ref(str(args.get("ref") or ""))
    if law is None:
        return None
    if key is None:
        return ToolResult("search_law", "error", title="조문·원문", notices=["조문 번호를 '제16조', '별표 8'처럼 적어 주십시오."])
    item = law["annexes"].get(key) if key.startswith("별표") else law["articles"].get(key)
    if item is None:
        return ToolResult("search_law", "error", title="조문·원문", notices=[f"{law['name']}에서 {key}를 찾지 못했습니다(삭제됐거나 번호가 다를 수 있습니다)."])
    title = f"{law['name']} {key}" + (f"({item['title']})" if key.startswith("제") and item.get("title") else "")
    text = item["text"]
    notices = [PDF_NOTE] if item.get("pdf") else []
    if str(args.get("view") or "text") == "effective":
        revs = sorted(set(re.findall(r"(?:개정|신설)\s*(\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.)", text)))
        eff = item.get("effective") or law.get("effective") or "(확인 못 함)"
        body = f"{title}의 근거 문서 시행일은 {eff}입니다." + (f" 원문에 적힌 개정·신설 표시: {', '.join(revs[-8:])}." if revs else " 원문에 개정 표시가 없습니다.")
        return _fixed(title, f"{body}\n{REF}", [_row(1, title, text)], notices)
    cut = len(text) > TEXT_MAX
    body = text[:TEXT_MAX] + ("\n…(길어서 앞부분만 보입니다. 전문은 국가법령정보센터에서 확인해 주십시오.)" if cut else "")
    return _fixed(title, f"{body}\n{REF}", [_row(1, title, text)], notices)


# ── 용어 ─────────────────────────────────────────────────────
def term(args: dict) -> ToolResult | None:
    q = _squeeze(re.sub(r"\(.*?\)", "", str(args.get("query") or "")))
    q = re.sub(r"(이|가|은|는|란|이란|의뜻|뜻|이뭐야|뭐야|무엇|무슨말)+$", "", q)
    if len(q) < 2:
        return None
    hits = []
    for t in data()["terms"]:
        name = _squeeze(re.sub(r"\(.*?\)", "", t["term"]))
        if name and (name == q or (len(q) >= 3 and (q in name or name in q))):
            hits.append((0 if name == q else 1, t))
    if not hits:
        return None  # 사전에 없는 말: 문서 검색으로
    hits.sort(key=lambda x: x[0])
    picked = [t for _, t in hits[:3]]
    lines, rows = [], []
    for i, t in enumerate(picked, start=1):
        src = f"{t['law']} {t.get('article') or ''} 정의".strip()
        lines.append(f"- {t['text']} ({src})")
        rows.append(_row(i, src, t["text"]))
    head = f"'{picked[0]['term']}'의 뜻은 법령 정의 조항에 이렇게 적혀 있습니다(원문 그대로)."
    return _fixed(f"용어: {picked[0]['term']}", "\n".join([head, *lines, REF]), rows)


# ── 배출허용기준·위반처분: 조각을 고르고 모델이 그 조각만 보고 답한다 ──────────
def _tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", text or "") if w not in _STOP]


def _score(text: str, words: list[str]) -> int:
    flat = _squeeze(text)
    return sum(1 for w in words if w in flat)


def limits_excerpts(args: dict) -> list[dict]:
    pol = str(args.get("pollutant") or "nox")
    lim = data()["limits"].get(pol)
    if not lim:
        return []
    src = "대기환경보전법 시행규칙 별표 8 배출허용기준(2020년 1월 1일부터 적용)"
    f8 = data()["laws"]["rule"]["annexes"]["별표8"]["file"]  # 시행령에도 별표 8이 있어 파일 경로로 가린다
    items = [c for c in lim["chunks"] if "이하" in c]  # 값이 있는 시설 항목만
    gen = [{"text": c, "source": src + " 비고 1", "file": f8} for c in lim["general"][:1]]
    words = _tokens(str(args.get("topic") or ""))
    if words:
        hit = [c for c in sorted(items, key=lambda c: -_score(c, words)) if _score(c, words) > 0][:3]
        if hit:
            return [{"text": c, "source": src, "file": f8} for c in hit] + gen
    # 시설을 말하지 않았거나 맞는 시설이 없으면: 시설 종류 목록 + '그 밖의 배출시설' 항목 + 비고(시설마다 다르다고 답하게)
    titles = [c.split("\n")[2].strip() for c in items if len(c.split("\n")) > 2]
    index = items[0].split("\n")[0] + " 배출허용기준의 시설 종류:\n" + "\n".join(titles) if items else ""
    other = [c for c in items if "그 밖의" in c][:1]
    return ([{"text": index, "source": src + " 시설 목록", "file": f8}] if index else []) + [{"text": c, "source": src, "file": f8} for c in other] + gen


def penalty_excerpts(args: dict) -> list[dict]:
    words = _tokens(str(args.get("query") or ""))
    if not words:
        return []
    scored = [(_score(p["parent"] + " " + p["text"], words), i, p) for i, p in enumerate(data()["penalty"])]
    best = [x for x in sorted(scored, key=lambda x: (-x[0], x[1])) if x[0] > 0][:3]
    return [{"text": (p["parent"] + "\n" if p["parent"] and not p["text"].startswith(p["parent"][:10]) else "") + p["text"], "source": p["source"], "file": p["file"]} for _, _, p in best]


def _question(card: str, args: dict) -> str:
    if card == "limits":
        pol = POLLUTANT_KO.get(str(args.get("pollutant") or "nox"), "")
        topic = str(args.get("topic") or "").strip()
        return f"{pol}의 배출허용기준" + (f"({topic})" if topic else "") + "과 표준산소농도 적용은 어떻게 되나"
    times = TIMES_KO.get(str(args.get("times") or "any"), "")
    return f"'{str(args.get('query') or '').strip()}' 위반이면 " + (f"{times} " if times else "") + "어떤 행정처분·과태료를 받나"


def excerpts_for(card: str, args: dict) -> list[dict]:
    return limits_excerpts(args) if card == "limits" else penalty_excerpts(args) if card == "penalty" else []


def to_hits(excerpts: list[dict]) -> list[Any]:
    from app import rag_query as rq

    def eff(e: dict) -> str:  # 별표 자체의 개정일(예: 별표 8은 2026-11-04). 모르면 시행규칙 시행일
        for law in data()["laws"].values():
            for key, a in law["annexes"].items():
                if e["file"] in (key, a.get("file")):
                    return a.get("effective") or law.get("effective") or ""
        return data()["laws"]["rule"].get("effective") or ""

    return [rq.Hit(rank=i, score=1.0, text=e["text"], meta={"title_ko": e["source"], "law_name": "", "effective_date": eff(e), "effective_status": "현행", "doc_id": e["file"]}, uri=e["file"])
            for i, e in enumerate(excerpts, start=1)]


def verbatim(card: str, args: dict, excerpts: list[dict], why: str) -> ToolResult:
    """모델 없이 고른 원문 조각만 보인다(로컬·모델 연결 전)."""
    q = _question(card, args)
    lines = [f"'{q}'에 해당하는 원문 조각입니다({why})."] + [f"[{i}] {e['source']}\n{e['text'][:900]}" for i, e in enumerate(excerpts, start=1)] + [REF]
    notices = [PDF_NOTE] if card == "penalty" else []
    return ToolResult("search_law", "ok", title=q, columns=COLS, rows=[_row(i, e["source"], e["text"]) for i, e in enumerate(excerpts, start=1)],
                      summary={"text": "\n".join(lines), "status": "ok", "model": None, "fixed": True, "source": "law_excerpts"}, notices=notices)


def answer(card: str, args: dict) -> ToolResult | None:
    """모델이 필요 없는 카드(조문·용어). 모델이 필요한 카드는 excerpts_for → (호출한 쪽에서) 요약."""
    if card == "law_text":
        return law_text(args)
    if card == "term":
        return term(args)
    return None


__all__ = ["PDF_NOTE", "answer", "excerpts_for", "law_text", "parse_ref", "term", "to_hits", "verbatim"]
