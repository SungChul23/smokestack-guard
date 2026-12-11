"""답의 숫자가 '그 굴뚝·그 물질'의 값인지 대조한다(12-10).

숫자가 결과 어딘가에 있는지만 보면(loop_agent.unsupported) 맞는 숫자를 다른 굴뚝·물질·시각에 붙인 답이 통과한다.
실제로 조회하지 않은 SOx 추이에 NOx의 최고값을 붙이고, 09시의 비율에 08시의 농도를 붙였다.
단위가 붙은 값(%, ppm, mg/Sm³)만 본다. 어느 굴뚝·물질 이야기인지 알 수 없는 줄은 넘어간다(틀렸다고 확신할 때만 잡는다).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.tools.core import ALL_ITEMS, ITEM_LABEL

LABELS = {v: k for k, v in ITEM_LABEL.items()}
PREDICTS = ("forecast", "decision_status", "decision_history", "decision_check", "needs_check")
_SKIP = ("stack_key", "site_id", "n_site_key", "rank", "n", "url", "hits")  # hits: 물질마다의 값은 <물질>_pct 칸으로 본다
_NUM = re.compile(r"(?<![\d.])\d[\d,]*(?:\.\d+)?")
_VAL = re.compile(r"(?:(?P<lo>\d[\d,]*(?:\.\d+)?)\s*%?\s*[–~∼-]\s*)?(?P<v>\d[\d,]*(?:\.\d+)?)\s*(?P<u>%p|%|ppm|mg/S?m)", re.I)
_ITEM = re.compile(r"(?<![A-Za-z가-힣])(?:(?P<nox>NOx|질소산화물)|(?P<sox>SOx|황산화물)|(?P<tsp>TSP|먼지)|(?P<hcl>HCl|염화수소)|(?P<nh3>NH3|암모니아)|(?P<hf>HF|불화수소)|(?P<co>CO|일산화탄소))(?![A-Za-z0-9])", re.I)
_STAGE_PCT = {70.0, 80.0, 90.0, 100.0}  # 단계의 경계는 어느 굴뚝의 값이 아니다
_ARTICLE = re.compile(r"제\s*\d+\s*조(?:의\s*\d+)?|별표\s*\d+|[가-힣]+보전법")
_LAW = re.compile(r"위반|행정처분|벌금|과태료|부과금|개선명령|개선계획서|조업정지|연속 \d+회|법령|보전법|[1-5]차\s*(?:위반|처분|:)")
_NO_OVER = re.compile(r"[,(:–—-]\s*초과[^,.]{0,8}없")  # 언제인지 말하지 않은 '초과 없음'. '오늘은 초과 없음'은 다른 때의 이야기일 수 있다


@dataclass
class Row:
    stack: str  # 비교용 이름. 빈 글이면 어느 굴뚝인지 정해지지 않은 값(지역 전체 등)
    item: str  # 물질 코드. 빈 글이면 물질이 정해지지 않은 값
    nums: list[float] = field(default_factory=list)
    limits: list[float] = field(default_factory=list)
    tool: str = ""
    over: list[float] = field(default_factory=list)  # 초과가 든 흐름의 최고 %


def norm(name: str) -> str:
    return re.sub(r"㈜|\(주\)|주식회사|\s", "", name)


def _f(x: str) -> float:
    return float(x.replace(",", ""))


def _cell(v: Any) -> list[float]:
    if isinstance(v, bool) or v is None:
        return []
    if isinstance(v, (int, float)):
        return [float(v)]
    return [_f(x) for x in _NUM.findall(v)] if isinstance(v, str) and not re.match(r"\d{4}-\d\d-\d\d", v) else []


def _stack(row: dict[str, Any], title: str) -> str:
    for k in ("subject", "place", "stack", "g0", "g1", "who"):
        v = row.get(k)
        if isinstance(v, str) and re.search(r"굴뚝 \S+$", v):
            return norm(title.split(" 사업장 정보")[0] + v if v.startswith("굴뚝 ") else v)
    m = re.match(r"(.+? 굴뚝 \d+(?:-\d+)?)(?= )", title)
    return norm(m[1]) if m else ""


def index(results: list[dict[str, Any]]) -> list[Row]:
    """결과들 → 굴뚝·물질이 붙은 값."""
    out: list[Row] = []
    for d in results:
        if d.get("tool") in ("search_law", "explain"):
            continue
        meta, title = d.get("meta") or {}, str(d.get("title") or "")
        for r in d.get("rows") or []:
            stack = _stack(r, title)
            item = next((LABELS[v] for k in ("item", "top_item", "g0", "g1", "g2") if isinstance(v := r.get(k), str) and v in LABELS), "") or LABELS.get(str(meta.get("item")), "")
            base, split = Row(stack, item, tool=d.get("tool") or ""), {}
            for k, v in r.items():
                if k in _SKIP or isinstance(v, str) and norm(v) == stack:
                    continue
                code = next((i for i in ALL_ITEMS if k.startswith(f"{i}_")), None)
                to = split.setdefault(code, Row(stack, code, tool=base.tool)) if code else base
                (to.limits if "limit" in k else to.nums).extend(_cell(v))
            out += [base, *split.values()]
        for x in (d.get("summary") or {}).get("by_item") or []:
            out.append(Row(_stack({}, title), x["code"], _cell(json.dumps({k: v for k, v in x.items() if k not in ("code", "top_at")}, ensure_ascii=False)), tool=d.get("tool") or "",
                           over=[x["top_pct"]] if x["over"] else []))
    return out


def _same(x: str, vals: list[float], rough: bool = False) -> bool:
    """반올림해 쓴 것까지 같은 값으로 본다. 정수로 줄이는 것은 100 이상이거나 범위의 끝(rough)일 때만."""
    v, d = _f(x), len(x.split(".")[1]) if "." in x else 0
    return any(abs(v - y) < 1e-9 or (d or v >= 100 or rough) and abs(v - y) <= 0.5 * 10**-d + 1e-9 for y in vals)


def _near(marks: list[tuple[int, str]], at: int, first: int) -> str:
    """값이 가리키는 이름: 이름이 먼저 나오는 줄은 바로 앞의 것, 값(first)이 먼저 나오는 줄은 바로 뒤의 것('212 ppm(가), 116 ppm(나)')."""
    if not marks:
        return ""
    if first < marks[0][0]:
        return next((m for p, m in marks if p > at), marks[-1][1])
    return [m for p, m in marks if p < at][-1] if at > marks[0][0] else marks[0][1]


def _marks(line: str, stacks: list[str]) -> tuple[list[tuple[int, str]], str]:
    """줄에 나온 굴뚝 이름의 자리와, 이름을 지운 줄(이름 속 글자를 물질·숫자로 읽지 않게)."""
    found: list[tuple[int, str]] = []
    for s in stacks:  # 긴 이름부터
        rx = r"(?:㈜|\(주\)|주식회사|\s)*".join(map(re.escape, s)) + r"(?![\d-])"
        while m := re.search(rx, line):
            found.append((m.start(), s))
            line = line[: m.start()] + "\x00" * (m.end() - m.start()) + line[m.end():]
    return sorted(found), line


_PAIR = "같은 칸의 값이 아니다"


def unpair(answer: str, results: list[dict[str, Any]]) -> str:
    """비율과 농도가 서로 다른 칸의 값이면 농도만 지운다. 줄을 통째로 빼면 초과한 굴뚝이 답에서 사라진다."""
    lines = answer.split("\n")
    for n, why in misplaced(answer, results):
        if _PAIR in why:
            for c in re.findall(r"[\d.,]*\d", why.split("%와 ")[1].split("은 ")[0]):
                lines[n] = re.sub(rf"(?:,\s*)?\**(?<![\d.]){re.escape(c)}\**\s*(?:ppm|mg/Sm³)\**", "", lines[n])
            lines[n] = re.sub(r"\s*\(\s*\)", "", lines[n])
    return "\n".join(lines)


def misplaced(answer: str, results: list[dict[str, Any]], told: str = "") -> list[tuple[int, str]]:
    """[(줄 번호, 이유)]. told: 질문·앞 대화 글(거기 있는 값은 다시 말할 수 있다)."""
    rows = index(results)
    stacks = sorted({r.stack for r in rows if r.stack}, key=len, reverse=True)
    free = _cell(told)
    out: list[tuple[int, str]] = []
    at_stack = at_item = ""
    for n, raw in enumerate(answer.split("\n")):
        marks, line = _marks(raw.replace("**", ""), stacks)
        items = [(m.start(), m.lastgroup or "") for m in _ITEM.finditer(line)]
        vals = list(_VAL.finditer(line))
        head = not vals and not re.match(r"\s*[-*] ", raw.replace("**", ""))
        if head and line.strip():  # 제목 줄: 아래 줄들이 무엇 이야기인지
            at_stack = marks[0][1] if len({m for _p, m in marks}) == 1 else ""
            at_item = items[0][1] if len({i for _p, i in items}) == 1 else ""
        elif len({m for _p, m in marks}) == 1 and not re.match(r"\s*[-*] ", raw):
            at_stack = marks[0][1]
        groups: dict[tuple[str, str], dict[str, list[str]]] = {}
        first = vals[0].start() if vals else 0
        for m in vals:
            stack, item = _near(marks, m.start(), first) or at_stack, _near(items, m.start(), first) or at_item
            kind = "pct" if m["u"].startswith("%") else "conc"
            fits = [r for r in rows if (not stack or not r.stack or r.stack == stack) and (not item or not r.item or r.item == item)]
            for x in (m["lo"], m["v"]):
                if not x or _f(x) in _STAGE_PCT or _same(x, free):
                    continue
                if not any(_same(x, r.nums + r.limits, bool(m["lo"])) for r in fits):
                    if any(_same(x, r.nums + r.limits) for r in rows):
                        out.append((n, f"{x}{m['u']}는 {' '.join(y for y in (ITEM_LABEL.get(item, ''), '그 굴뚝' if stack else '') if y)}의 결과에 없는 값이다"))
                elif _NO_OVER.search(line) and any(_same(x, r.over) for r in fits):
                    out.append((n, f"최고 {x}%인 이 흐름에는 초과가 든 구간이 있다"))
                elif not any(_same(x, r.limits) for r in fits):
                    groups.setdefault((stack, item), {}).setdefault(kind, []).append(x)
        for (stack, item), g in groups.items():
            if not stack or len(g.get("pct", [])) != 1 or not g.get("conc"):
                continue
            p, fits = g["pct"][0], [r for r in rows if r.stack == stack and (not item or r.item in ("", item))]
            limits = [y for r in fits for y in r.limits if y]
            if not any(_same(p, r.nums) and any(_same(c, r.nums) for c in g["conc"]) for r in fits) and not any(abs(100 * _f(c) / y - _f(p)) < 0.6 for c in g["conc"] for y in limits):
                out.append((n, f"{p}%와 {', '.join(g['conc'])}은 {_PAIR}(다른 시각이나 다른 집계)"))
        who = _near(marks, line.find("예측"), line.find("예측")) if len(marks) == 1 else at_stack
        if "예측" in line and who and not any(r.stack == who and r.tool in PREDICTS for r in rows):
            out.append((n, "이 굴뚝의 AI 예측은 조회하지 않았다(없는 것이 아니다)"))
    return out


def uncited_law(text: str, facts: str) -> list[int]:
    """찾은 글에 없는 법 이름·조문·별표를 적은 줄. 법령은 검색한 요약으로만 말한다."""
    have = {re.sub(r"\s", "", x) for x in _ARTICLE.findall(facts)}
    return [n for n, line in enumerate(text.split("\n")) if any(re.sub(r"\s", "", x) not in have for x in _ARTICLE.findall(line))]


def without_law(text: str) -> str:
    """법령 요약을 코드가 붙일 때, 모델이 따로 쓴 법령 판단 문장을 뺀다(측정값이 든 문장은 둔다)."""
    out = []
    for line in text.split("\n"):
        parts = re.split(r"(?<=다\.)\s+", line)
        keep = [p for p in parts if not _LAW.search(p) or _VAL.search(p)]
        if keep or not line.strip():
            out.append(line if len(keep) == len(parts) else " ".join(keep))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def says_any(answer: str, d: dict[str, Any]) -> bool:
    """답이 이 결과의 측정값을 하나라도 말했나. 값이 없는 결과면 True."""
    vals = [x for r in index([d]) for x in r.nums]
    return not vals or any(_same(x, vals) for m in _VAL.finditer(answer) for x in (m["lo"], m["v"]) if x)
