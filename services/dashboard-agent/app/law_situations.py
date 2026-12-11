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

# 행정처분(시행규칙 별표 36)은 칸 이름을 붙인 행(law_data/annex36_rows.json)으로 넣는다. 원문 사본은 표가 줄글로 풀려
# '근거 법령' 칸(법 제33조·제34조·제36조)이 단계 칸 앞에 세 줄로 놓이고, 모델이 그것을 1·2·3차로 읽었다(12-11 실측 #14, 운영 답에도 같은 순서)
# 배출허용기준을 넘은 경우의 처분: 지식 기반 문서는 '특별대책지역 외' 줄이 쪽 경계에서 잘려 안과 밖의 단계가 뒤섞였다(12-10)
OVER_STEPS = ("rule", "별표36", "row:2.가.7")
# 측정자료를 보내지 않은 경우의 처분: 검색은 '고의로 작동하지 않음'·'고장 방치'의 다른 단계를 가져와 그것으로 답했다(12-10 운영 6건)
NOT_SENT = ("rule", "별표36", "row:2.나.6")
ROWS36 = Path(__file__).with_name("law_data") / "annex36_rows.json"

# 상황: (뜻 — 모델이 고를 때 보는 글, 반드시 넣을 마디, 그 안에서 찾을 문서)
# 마디: (법, 조, 고르기) — "" 조 전체 · "1" 1항 · "3.4" 3항 4호 · "kw:말" 그 말이 든 가장 아래 마디들 · 별표는 "span:시작 말|끝 말|출처 표시"(끝 말 앞까지, 표시가 없으면 첫 글자 + 호)
SITUATIONS: dict[str, tuple[str, list[tuple[str, str, str]], list[str]]] = {
    "exceed": ("배출허용기준을 넘었을 때 받는 명령·해야 할 일",
               [TMS_RULE, OVER_STEPS, ("act", "제16조", "1"), ("act", "제33조", ""), ("act", "제34조", "1"), ("decree", "제21조", "1")], ["air-rule_appx-36"]),
    "penalty_steps": ("위반 횟수(1·2·3차)별 행정처분", [TMS_RULE, OVER_STEPS, NOT_SENT], ["air-rule_appx-36"]),
    "charge": ("초과부과금", [TMS_RULE, ("act", "제35조", "1"), ("decree", "제25조", "1")], ["air-decree_appx-04"]),
    "no_device": ("측정기기 부착 대상·안 달았을 때", [("act", "제32조", "1"), ("decree", "제17조", "1")], ["air-decree_appx-03", "air-rule_appx-36"]),
    "device_fault": ("측정기기 고장·운영관리기준·관리 소홀", [("act", "제32조", "3.2"), ("act", "제32조", "4"), ("act", "제32조", "5")], ["air-rule_appx-09", "air-rule_appx-36"]),
    "falsify": ("측정값 조작·거짓 기록", [("act", "제32조", "3.4"), ("act", "제90조", "kw:측정기기"), ("act", "제91조", "kw:측정기기")], []),
    "missing": ("측정자료 누락·무효자료·대체자료", [("center", "제7조", "")], ["tms-center_appx-01"]),
    "transmit": ("측정자료 전송(보내지 않았을 때의 처분 포함)·실시간 공개", [NOT_SENT, ("decree", "제19조", "1"), ("decree", "제19조의2", ""), ("center", "제9조", "")], ["tms-center_appx-02", "air-rule_appx-09"]),
    "records": ("운영기록 보존", [("rule", "제36조", "1")], ["e-record-notice"]),
    "fine": ("과태료", [("act", "제94조", "kw:제32조")], ["air-decree_appx-15"]),
    "inspection": ("측정기기 정도검사", [], ["type-approval-notice_appx-07", "type-approval-notice_appx-07-1"]),
    "limits": ("배출허용기준 값", [], ["air-rule_appx-08"]),
    "exceed_judge": ("무엇을 초과로 보나(30분 평균 등 판정 방식)", [TMS_RULE, ("center", "제2조", "kw:30분")], ["tms-center", "air-rule_appx-08"]),
}

# ── 행위 단위 지도(12-11 비교안, LAW_SITUATION_MAP) ──────────────────────────────
# v1(위 SITUATIONS)은 '무슨 일을 했나'(초과·미전송)와 '어떤 제재인가'(과태료·부과금·처분)를 한 목록에 섞어,
# '벌금'이라는 말에 fine이 골라져 다른 행위(측정기기 관리)의 과태료가 들어왔다(12-11 실측 #22·#23·#12).
# 아래 표는 행위마다 그 행위에 걸리는 모든 결과를 꼬리표와 함께 둔다. 꼬리표: 요건·의무·참고(늘 넣음), 처분·부과금·과태료·벌칙(제재).
#   act          : 모델은 행위(아래 이름)만 고르고, 그 행위의 마디를 모두 넣는다.
#   act_sanction : 모델이 제재(sanction)도 고르면 그 제재의 마디만 넣는다. 그 행위에 없는 제재를 고르면 그 행위의 제재를 모두 넣는다.
SANCTIONS = ("처분", "부과금", "과태료", "벌칙")
_ALWAYS = ("요건", "의무", "참고")
ACTS: dict[str, tuple[str, list[tuple[str, tuple[str, str, str]]], list[str]]] = {
    "exceed": ("측정값이 배출허용기준을 넘음(초과)",
               [("요건", TMS_RULE), ("의무", ("act", "제16조", "1")), ("처분", ("act", "제33조", "")), ("처분", ("act", "제34조", "1")), ("처분", OVER_STEPS),
                ("처분", ("rule", "별표36", "row:2.가.11")), ("의무", ("decree", "제21조", "1")), ("부과금", ("act", "제35조", "1")), ("부과금", ("decree", "제25조", "1"))],
               ["air-rule_appx-36", "air-decree_appx-04"]),
    "not_sent": ("측정자료를 관제센터에 보내지 않음(미전송·미수신·전송 끊김)",
                 [("의무", ("decree", "제19조", "1")), ("처분", ("rule", "별표36", "row:2.나.6.나")), ("과태료", ("act", "제94조", "kw:제32조제4항")),
                  ("벌칙", ("act", "제92조", "kw:제32조제5항")), ("참고", ("center", "제7조", ""))],
                 ["air-rule_appx-09", "air-decree_appx-15"]),
    "device_fault": ("측정기기 고장·방치·운영관리기준을 지키지 않음",
                     [("의무", ("act", "제32조", "3.2")), ("의무", ("act", "제32조", "4")), ("처분", ("act", "제32조", "5")), ("처분", ("rule", "별표36", "row:2.나.3")),
                      ("처분", ("rule", "별표36", "row:2.나.6.가")), ("과태료", ("act", "제94조", "kw:제32조제3항제2호")), ("과태료", ("act", "제94조", "kw:제32조제4항"))],
                     ["air-rule_appx-09", "air-decree_appx-15"]),
    "falsify": ("측정기기 조작·거짓 기록·고의로 작동하지 않음·고의 훼손",
                [("의무", ("act", "제32조", "3")), ("처분", ("rule", "별표36", "row:2.나.2")), ("처분", ("rule", "별표36", "row:2.나.4")),
                 ("처분", ("rule", "별표36", "row:2.나.5")), ("벌칙", ("act", "제90조", "kw:제32조제3항"))], []),
    "no_device": ("측정기기 부착 대상·달지 않음",
                  [("의무", ("act", "제32조", "1")), ("의무", ("decree", "제17조", "1")), ("처분", ("rule", "별표36", "row:2.나.1")), ("벌칙", ("act", "제90조", "kw:제32조제1항"))],
                  ["air-decree_appx-03"]),
    "exceed_judge": ("무엇을 초과로 보나(30분 평균, 몇 번 넘어야 처분인가)", [("요건", TMS_RULE), ("요건", ("center", "제2조", "kw:30분"))], ["tms-center", "air-rule_appx-08"]),
    "invalid_data": ("무효자료·대체자료(관제센터가 자료를 어떻게 처리하나)", [("참고", ("center", "제7조", ""))], ["tms-center_appx-01"]),
    "publish": ("측정결과 실시간 공개", [("의무", ("decree", "제19조의2", "")), ("참고", ("center", "제9조", ""))], ["tms-center_appx-02"]),
    "records": ("운영기록 보존", [("의무", ("rule", "제36조", "1"))], ["e-record-notice"]),
    "inspection": ("측정기기 정도검사", [], ["type-approval-notice_appx-07", "type-approval-notice_appx-07-1"]),
    "limits": ("배출허용기준 값(시설·물질별 농도)", [], ["air-rule_appx-08"]),
}


def map_mode() -> str:
    """v1(지금) · act · act_sanction. 시험·비교 실행에서 바꾼다."""
    import os

    m = os.environ.get("LAW_SITUATION_MAP", "v1")
    return m if m in ("v1", "act", "act_sanction") else "v1"


def situation_names(mode: str | None = None) -> list[str]:
    return list(SITUATIONS if (mode or map_mode()) == "v1" else ACTS)


def situation_meaning(name: str, mode: str | None = None) -> str:
    table = SITUATIONS if (mode or map_mode()) == "v1" else ACTS
    return table[name][0] if name in table else ""


def _act_nodes(name: str, sanctions: list[str] | None, mode: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    _m, tagged, docs = ACTS[name]
    want = [x for x in (sanctions or []) if x in SANCTIONS] if mode == "act_sanction" else []
    if want and not any(tag in want for tag, _n in tagged):
        want = []  # 그 행위에 없는 제재를 물었으면 그 행위의 제재를 모두 보여 준다
    return [n for tag, n in tagged if not want or tag in _ALWAYS or tag in want], docs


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
    if sel.startswith("row:"):
        text = row_text(sel[4:])
        return [(f"{jo} {row_label(sel[4:])}", text)] if text else []
    if sel.startswith("span:"):
        text = _laws()[law]["annexes"].get(jo, {}).get("text", "")
        head, tail, *label = sel[5:].split("|")
        start = text.find(head)
        end = text.find(tail, start)
        return [(f"{jo} {label[0] if label else text[start] + '호'}", re.sub(r"===== PAGE \d+ =====\n", "", text[start:end]).strip())] if 0 <= start < end else []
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


def node_hit(law: str, where: str, text: str, target: str = "situation") -> rq.Hit:
    """원문 사본의 한 마디 → 근거 조각(머리말은 지식 기반 조각과 같은 모양)."""
    a = _laws()[law]
    meta = {"doc_id": LAWDOC.get(law, law), "law_name": a["name"], "title_ko": f"{a['name']} {where}", "effective_date": a.get("effective", "?"),
            "effective_status": "현행", "source": "원문 사본"}
    return rq.Hit(0, 1.0, text, meta, "", target)


def annexes() -> dict[str, list[str]]:
    """원문 사본에 있는 별표: 법 → 별표 이름들."""
    return {law: list(v.get("annexes") or {}) for law, v in _laws().items() if law in LAWDOC and v.get("annexes")}


@cache
def _rows36() -> dict[str, dict]:
    return {r["id"]: r for r in json.loads(ROWS36.read_text(encoding="utf-8"))["rows"]}


def row_label(rid: str) -> str:
    """'2.가.7' → '제2호가목7)', '2.나.6.나' → '제2호나목6)나)'."""
    ho, mok, num, *sub = rid.split(".")
    return f"제{ho}호{mok}목{num})" + "".join(f"{x})" for x in sub)


def _steps(r: dict) -> str:
    return " / ".join(f"{i}차 위반: {x}" for i, x in enumerate(r["steps"], 1)) if r["steps"] else ""


def row_text(rid: str) -> str:
    """별표 36의 한 행(아래 행이 있으면 함께)을 칸 이름을 붙인 글로. 모르는 행이면 빈 글."""
    rows = _rows36()
    r = rows.get(rid)
    if not r:
        return ""
    top = rows.get(r.get("parent", "")) or r
    lines = [f"{row_label(top['id'])} {top['what']} (근거 법령: {top['law']})" + (f" — {_steps(top)}" if top["steps"] else "")]
    kids = [k for k in rows.values() if k.get("parent") == top["id"] and (k is r or r is top)]
    lines += [f"  {k['id'].rsplit('.', 1)[1]}) {k['what']} — {_steps(k)}" for k in kids]
    return "\n".join(lines)


def find_rows36(keyword: str) -> list[str]:
    """위반사항(위 행 포함)에 그 말이 든 별표 36 행. 띄어쓰기는 무시한다."""
    kw, rows = _squeeze(keyword), _rows36()
    return [rid for rid, r in rows.items() if kw and kw in _squeeze(f"{(rows.get(r.get('parent', '')) or {}).get('what', '')}{r['what']}")]


def read_annex(law: str, annex: str, keyword: str, cap: int = 4000) -> list[tuple[str, str]]:
    """별표 원문에서 그 말이 든 줄과 앞뒤 줄(표의 머리·이어진 행). 띄어쓰기는 무시한다. 지식 기반 사본과 달리 쪽 경계에서 끊기지 않는다(12-11).
    시행규칙 별표 36은 칸 이름을 붙인 행으로 돌려준다(위 ROWS36)."""
    if law == "rule" and annex == "별표36" and (hit := find_rows36(keyword)):
        body = "\n".join(dict.fromkeys(row_text(rid) for rid in hit))[:cap]
        return [(f"{annex} ('{keyword}' 부분, 1차·2차·3차·4차 위반 순)", body)]
    text = re.sub(r"===== PAGE \d+ =====\n", "", ((_laws().get(law) or {}).get("annexes") or {}).get(annex, {}).get("text", ""))
    kw = _squeeze(keyword)
    if not text or not kw:
        return []
    lines = text.split("\n")
    spans: list[list[int]] = []
    for i, line in enumerate(lines):
        if kw in _squeeze(line) or (i + 1 < len(lines) and kw in _squeeze(line + lines[i + 1]) and kw not in _squeeze(lines[i + 1])):
            lo, hi = max(0, i - 6), min(len(lines), i + 14)
            if spans and lo <= spans[-1][1]:
                spans[-1][1] = hi
            else:
                spans.append([lo, hi])
    out, total = [], 0
    for lo, hi in spans:
        head = next((i for i in range(lo - 1, -1, -1) if "1차2차" in _squeeze(lines[i])), None)  # 위반 차수 열 머리는 표 맨 위에 한 번만 있다(별표 36)
        top = lines[max(0, head - 2): head + 1] if head is not None else []
        body = "\n".join([*([f"[표 머리] {' / '.join(x.strip() for x in top)}"] if top else []), *lines[lo:hi]]).strip()
        if total and total + len(body) > cap:
            break
        out.append(body[:cap])
        total += len(body)
    return [(f"{annex} ('{keyword}' 부분)", "\n…\n".join(out))] if out else []


def local_hits(situations: list[str], sanctions: list[str] | None = None, mode: str | None = None) -> tuple[list[rq.Hit], list[str]]:
    """상황들 → (반드시 넣을 원문 마디, 그 안에서 찾을 문서 id). 모르는 상황은 건너뛴다. mode가 act·act_sanction이면 행위 단위 지도(ACTS)."""
    mode = mode or map_mode()
    hits, docs, seen = [], [], set()
    for s in situations:
        if mode == "v1" and s in SITUATIONS:
            _meaning, nodes, annex = SITUATIONS[s]
        elif mode != "v1" and s in ACTS:
            nodes, annex = _act_nodes(s, sanctions, mode)
        else:
            continue
        for law, jo, sel in nodes:
            for where, text in pick(law, jo, sel):
                if text in seen:
                    continue
                seen.add(text)
                hits.append(node_hit(law, where, text))
        docs += [d for d in annex if d not in docs]
    return hits, docs


def menu(mode: str | None = None) -> str:
    """search_law의 situation 칸 설명(모델이 뜻으로 고른다)."""
    return "; ".join(f"{k}={v[0]}" for k, v in (SITUATIONS if (mode or map_mode()) == "v1" else ACTS).items())
