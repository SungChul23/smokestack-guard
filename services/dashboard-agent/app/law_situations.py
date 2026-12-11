"""상황 지도(2026-12-08): '초과하면 어떻게 돼?'처럼 상황을 묻는 법령 질문에 반드시 넣을 원문 마디.

- 법령 Agent는 search_law의 situation(아래 뜻 중 0~2개)만 고른다. 어느 조문인지는 사람이 한 번 정해 둔 이 표가 정한다.
- 원문은 카드가 쓰는 law_data/law_excerpts.json(손질 없음)의 조문을 조 → 항 → 호 → 목으로 잘라(요약 없음) 필요한 마디만 넣는다.
  긴 조문(법 32조 1,871자)을 통째로 넣으면 근거가 길어지고, 상황에 필요한 것은 한 마디(32조 ③4호 약 50자)다.
- 별표는 그 문서 안 지식 기반 검색 상위 2개(별표 표는 원문 사본에서 줄 단위로 잘 잘리지 않는다: 12-08 시험에서 표 머리만 골라 답이 빠짐).
- 근거: 법령 질문 24개 검색 확인(12-08) — 지금 방식 16/24 → 상황 지도 + 검색 24/24, 근거 평균 약 6천 자.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from app import rag_query as rq

DATA = Path(__file__).with_name("law_data") / "law_excerpts.json"
LAWDOC = {"act": "air-act", "decree": "air-decree", "rule": "air-rule", "center": "tms-center"}

# 자동측정 사업장의 초과 판단·처분 요건(시행규칙 별표 8 제3호 가~라목 머리): 검색은 같은 별표의 다른 조각(가동개시 인정시간)을 먼저 가져왔다(12-10)
TMS_RULE = ("rule", "별표8", "span:3. 굴뚝 원격감시체계 관제센터로|1) 천재지변")

# 상황: (뜻 — 모델이 고를 때 보는 글, 반드시 넣을 마디, 그 안에서 찾을 문서)
# 마디: (법, 조, 고르기) — "" 조 전체 · "1" 1항 · "3.4" 3항 4호 · "kw:말" 그 말이 든 가장 아래 마디들 · 별표는 "span:시작 말|끝 말"(끝 말 앞까지)
SITUATIONS: dict[str, tuple[str, list[tuple[str, str, str]], list[str]]] = {
    "exceed": ("배출허용기준을 넘었을 때 받는 명령·해야 할 일",
               [TMS_RULE, ("act", "제16조", "1"), ("act", "제33조", ""), ("act", "제34조", "1"), ("decree", "제21조", "1")], ["air-rule_appx-36"]),
    "penalty_steps": ("위반 횟수(1·2·3차)별 행정처분", [TMS_RULE], ["air-rule_appx-36"]),
    "charge": ("초과부과금", [TMS_RULE, ("act", "제35조", "1"), ("decree", "제25조", "1")], ["air-decree_appx-04"]),
    "no_device": ("측정기기 부착 대상·안 달았을 때", [("act", "제32조", "1"), ("decree", "제17조", "1")], ["air-decree_appx-03", "air-rule_appx-36"]),
    "device_fault": ("측정기기 고장·운영관리기준·관리 소홀", [("act", "제32조", "3.2"), ("act", "제32조", "4"), ("act", "제32조", "5")], ["air-rule_appx-09", "air-rule_appx-36"]),
    "falsify": ("측정값 조작·거짓 기록", [("act", "제32조", "3.4"), ("act", "제90조", "kw:측정기기"), ("act", "제91조", "kw:측정기기")], []),
    "missing": ("측정자료 누락·무효자료·대체자료", [("center", "제7조", "")], ["tms-center_appx-01"]),
    "transmit": ("측정자료 전송·실시간 공개", [("decree", "제19조", "1"), ("decree", "제19조의2", ""), ("center", "제9조", "")], ["tms-center_appx-02", "air-rule_appx-09"]),
    "records": ("운영기록 보존", [("rule", "제36조", "1")], ["e-record-notice"]),
    "fine": ("과태료", [("act", "제94조", "kw:제32조")], ["air-decree_appx-15"]),
    "inspection": ("측정기기 정도검사", [], ["type-approval-notice_appx-07", "type-approval-notice_appx-07-1"]),
    "limits": ("배출허용기준 값", [], ["air-rule_appx-08"]),
    "exceed_judge": ("무엇을 초과로 보나(30분 평균 등 판정 방식)", [TMS_RULE, ("center", "제2조", "kw:30분")], ["tms-center", "air-rule_appx-08"]),
}

_CIRC = "".join(chr(c) for c in range(0x2460, 0x2474))  # ①..⑳
_HANG = re.compile(f"([{_CIRC}])")
_HO = re.compile(r"(?:^|\n)\s*(\d+(?:의\d+)?)\.\s")
_MOK = re.compile(r"(?:^|\n)\s*([가-하])\.\s")


def _split(text: str, rx: re.Pattern) -> tuple[str, list[tuple[str, str]]]:
    """rx로 시작하는 마디로 나눔 → (머리글, [(번호, 글)])."""
    ms = list(rx.finditer(text))
    if not ms:
        return text, []
    return text[: ms[0].start()], [(m.group(1), text[m.start():(ms[i + 1].start() if i + 1 < len(ms) else len(text))].strip()) for i, m in enumerate(ms)]


def _node(label: str, text: str, lead: str = "", kids: list | None = None) -> dict:
    return {"label": label, "text": text.strip(), "lead": lead.strip(), "kids": kids or []}


def _ho_level(text: str) -> tuple[str, list[dict]]:
    lead, hos = _split(text, _HO)
    return lead, [_node(f"{n}호", t, "", [_node(f"{m}목", mt) for m, mt in _split(t, _MOK)[1]]) for n, t in hos]


def build_article(jo: str, a: dict) -> dict:
    text, title = a["text"], a.get("title", "")
    head, hangs = _split(text, _HANG)
    if hangs:
        kids = []
        for i, (_c, t) in enumerate(hangs, 1):
            lead, hos = _ho_level(t)
            kids.append(_node(f"{i}항", t, lead, hos))
        return _node(f"{jo}({title})", text, head, kids)
    lead, hos = _ho_level(text)
    return _node(f"{jo}({title})", text, lead, hos)


@cache
def _laws() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))["laws"]


@cache
def tree() -> dict[str, dict[str, dict]]:
    """법 → 조 → 마디 트리(원문 그대로)."""
    return {law: {jo: build_article(jo, a) for jo, a in v.get("articles", {}).items()} for law, v in _laws().items() if law in LAWDOC}


def _squeeze(s: str) -> str:
    return re.sub(r"\s", "", s or "")


def pick(law: str, jo: str, sel: str) -> list[tuple[str, str]]:
    """→ [(출처 표시, 근거 글)]. 호를 넣을 때는 그 항의 머리 문장('다음 각 호의 행위를 하여서는 아니 된다')을 앞에 붙인다."""
    if sel.startswith("span:"):
        text = _laws()[law]["annexes"].get(jo, {}).get("text", "")
        head, tail = sel[5:].split("|")
        start = text.find(head)
        end = text.find(tail, start)
        return [(f"{jo} {text[start]}호", re.sub(r"===== PAGE \d+ =====\n", "", text[start:end]).strip())] if 0 <= start < end else []
    a = tree().get(law, {}).get(jo)
    if not a:
        return []
    head = a["label"]
    if sel == "":
        return [(head, a["text"])]
    if sel.startswith("kw:"):
        kw, out = sel[3:], []

        def walk(n: dict, where: str, ctx: str) -> None:
            hit = [c for c in n["kids"] if kw in _squeeze(c["text"])]
            if not hit:
                if kw in _squeeze(n["text"]):
                    out.append((f"{head} {where}".strip(), (f"{ctx} … " if ctx else "") + n["text"]))
                return
            for c in hit:
                walk(c, f"{where} {c['label']}".strip(), n["lead"] or ctx)

        walk(a, "", "")
        return out
    n, where, ctx, idx = a, [], "", [int(x) for x in sel.split(".")]
    for i in idx:
        if i - 1 >= len(n["kids"]):
            return [(head, a["text"])]  # 마디가 없으면(원문이 바뀜) 조 전체
        ctx = n["lead"] or ctx
        n = n["kids"][i - 1]
        where.append(n["label"])
    return [(f"{head} {' '.join(where)}", (f"{ctx} … " if len(idx) > 1 and ctx else "") + n["text"])]


def local_hits(situations: list[str]) -> tuple[list[rq.Hit], list[str]]:
    """상황들 → (반드시 넣을 원문 마디, 그 안에서 찾을 문서 id). 모르는 상황은 건너뛴다."""
    laws, hits, docs, seen = _laws(), [], [], set()
    for s in situations:
        if s not in SITUATIONS:
            continue
        _meaning, nodes, annex = SITUATIONS[s]
        for law, jo, sel in nodes:
            for where, text in pick(law, jo, sel):
                if text in seen:
                    continue
                seen.add(text)
                name = laws[law]["name"]
                meta = {"doc_id": LAWDOC[law], "law_name": name, "title_ko": f"{name} {where}", "effective_date": laws[law].get("effective", "?"),
                        "effective_status": "현행", "source": "원문 사본"}
                hits.append(rq.Hit(0, 1.0, text, meta, "", "situation"))
        docs += [d for d in annex if d not in docs]
    return hits, docs


def menu() -> str:
    """search_law의 situation 칸 설명(모델이 뜻으로 고른다)."""
    return "; ".join(f"{k}={v[0]}" for k, v in SITUATIONS.items())
