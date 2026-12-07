"""이름 사실 한 줄(12-06): 질문 속 이름 조각을 사업장 목록에 있는 것만 잡아, 쓴 그대로와 목록 후보를 맥락에 보인다(정하지는 않는다).

Haiku가 '광잉 포스코'에서 오타 난 지역을 지우고 '포스코' 13곳 전체로 부르던 것(12-06 고정 31문항). 남은 글을 이름으로 보지 않는다:
일상 회화 28문장에서 이름이 잡힌 것 0(12-06 무료 검사).
"""

from __future__ import annotations

import re
from typing import Any


def spot_names(q: str, sites) -> list[str]:
    """질문 속 이름 조각: 사업장 이름 목록에 실제로 있는 것만(남은 글을 이름으로 보지 않는다).
    - 회사 이름과 같거나(2자 이상), 회사 이름의 앞부분(3자 이상), 회사 이름 안(4자 이상)이면 이름.
      단 업종 말('에너지')·지역 말('화성')인 회사 이름은 혼자서는 이름이 아니다.
    - 처음 잡힌 이름 바로 옆 말은 그 회사 사업장의 지역·지점 말과 같거나 자모가 닮을 때만 붙인다('광잉 포스코', '이청 하이닉스').
      회화 말('이번엔'·'내일'·'모든')은 붙지 않고, 붙인 말 옆으로 번지지 않는다."""
    from app.site_names import CORP, _sim, norm

    comps: dict[str, list] = {}
    for s in sites:
        if len(s.company) >= 2:
            comps.setdefault(s.company, []).append(s)
    places = set().union(*(s.clues for s in sites))

    def weak(w: str) -> bool:  # 업종 말·지역 말
        return w in places or len({s.company for s in sites if w in s.full and not s.full.startswith(w)}) >= 3

    def bare(t: str) -> str:
        return norm(re.sub(r"(?:은|는|이|가|을|를|의|에|에서|들|도|으로|로|랑|하고|만)$", "", t))

    toks = [t for t in re.split(r"[\s?？!.,~]+", CORP.sub(" ", q)) if t]
    hit: dict[int, list[str]] = {}  # 토큰 위치 → 걸린 회사들
    for i, t in enumerate(toks):
        w = bare(t)
        if len(w) < 2 or weak(w):
            continue
        cs = [c for c in comps if c == w or (len(w) >= 3 and c.startswith(w)) or (len(w) >= 4 and w in c)]
        if cs:
            hit[i] = cs
    keep = dict.fromkeys(hit, True)
    for i, cs in hit.items():  # 바로 옆만(번지지 않게)
        for j in (i - 1, i + 1):
            if j in hit or not (0 <= j < len(toks)):
                continue
            w = bare(toks[j])
            if len(w) < 2:
                continue
            clues = {k for c in cs for s in comps[c] for k in s.clues | {s.branch} if len(k) >= 2}
            if w in clues or any(_sim(w, k) >= 0.6 for k in clues if abs(len(k) - len(w)) <= 1):
                keep[j] = True
    out, cur = [], []
    for i, t in enumerate(toks):
        if keep.get(i):
            cur.append(bare(t))
        elif cur:
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def name_hint(db: Any, question: str) -> str:
    """'[이름] '광잉 포스코'(쓴 그대로 name에) → 목록 후보: ㈜포스코 광양제철소, ㈜포스코 포항제철소' 같은 한 줄. 이름이 없거나 못 찾으면 빈 글."""
    from app.site_names import match, parse

    try:
        rows = db.query("SELECT site_id, display_name, region_sido, region_sigungu FROM ref.site")
    except Exception:  # noqa: BLE001 이름 줄은 덤이다
        return ""
    sites = [parse(r["site_id"], r["display_name"], r.get("region_sido") or "", r.get("region_sigungu") or "") for r in rows]
    if not sites:
        return ""
    parts = []
    for name in spot_names(question, sites)[:2]:
        _how, found = match(name, sites)
        if not found:
            continue
        cand = ", ".join(s.name for s in found[:3]) + (f" 외 {len(found) - 3}곳" if len(found) > 3 else "")
        parts.append(f"'{name}'(쓴 그대로 name에) → 목록 후보: {cand}")
    return ("[이름] " + " / ".join(parts)) if parts else ""
