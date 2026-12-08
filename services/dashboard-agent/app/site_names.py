"""사업장 이름 조각(12-06): 정식 이름을 회사 · 지점 · 지역 단서로 나눈다. 이름 찾기(통째로 못 찾을 때)가 쓴다.

예) '㈜포스코 광양제철소' → 회사 '포스코', 지점 '광양제철소', 단서 {'광양제철소', '광양'} + 주소 시군('광양')
    '한국남동발전㈜분당발전본부' → 회사 '한국남동발전', 지점 '분당발전본부', 단서 {'분당발전본부', '분당'}
    '양산시자원회수시설'(법인 표기·띄어쓰기 없음) → 회사 = 이름 전체
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

CORP = re.compile(r"㈜|\(주\)|주식회사|\(유\)|유한회사|\(재\)|\(사\)|㈔|\(합\)")
_PAREN = re.compile(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
# 지점 말 끝의 시설 꼬리(떼면 지역·지점 단서가 남는다: 광양제철소 → 광양)
_TAIL = re.compile(r"(?:제?\d*(?:공장|사업장|지점|제철소|발전본부|발전소|빛드림본부|드림본부|본부|사업부|사업소|사업처|센터|지사|캠퍼스|연구소|공단|단지|화력|복합|열병합))+$")
# 이름 비교용 영문·한글 표기 짝(입력은 어느 쪽으로 써도 된다)
ALIAS = {"soil": "에스오일", "sk": "에스케이", "lg": "엘지", "gs": "지에스", "cj": "씨제이", "kcc": "케이씨씨", "ls": "엘에스", "hd": "에이치디", "kg": "케이지", "dl": "디엘", "oci": "오씨아이"}


def norm(text: str) -> str:
    """비교용: 법인 표기·괄호 기호·띄어쓰기·문장부호를 지우고 영문은 소문자, 영문 약칭은 한글 표기로."""
    t = CORP.sub(" ", str(text or ""))
    t = re.sub(r"[()\[\]·.,\-_/&]", " ", t).lower()
    t = "".join(t.split())
    t = re.sub(r"제(?=\d)", "", t)  # '울산제2공장' = '울산 2공장'(숫자 앞 '제'만. '제강'·'제철'은 그대로)
    t = t.replace("에쓰", "에스")  # 'S-OIL'을 '에쓰오일'로도 쓴다(12-07 운영: '에스오일'을 못 찾음, 목록 표기는 'S-OIL㈜ 온산공장')
    for en, ko in ALIAS.items():
        t = t.replace(en, ko)
    return t


def variants(text: str) -> list[str]:
    """영문 약칭을 한글·영문 두 표기로('SK에너지' → 'SK에너지', '에스케이에너지'). 이름 원문에는 두 표기가 섞여 있다(12-06 표본)."""
    t = str(text or "")
    out = [t]
    ko = re.sub("|".join(ALIAS), lambda m: ALIAS[m.group(0).lower()], t, flags=re.I)
    en = t
    for e, k in ALIAS.items():
        en = en.replace(k, e.upper())
    for v in (ko, en):
        if v not in out:
            out.append(v)
    return out


@dataclass
class SiteName:
    site_id: str
    name: str
    company: str  # 비교용(norm) 회사 이름
    branch: str  # 비교용 지점 이름(없으면 '')
    clues: set[str] = field(default_factory=set)  # 지점·지역 단서(비교용)
    full: str = ""  # 비교용 정식 이름 전체


def _strip_tail(token: str) -> str:
    return _TAIL.sub("", token)


def _own_muni(body: str, sido: str, sigungu: str) -> str:
    """이름 앞이 그 사업장 주소의 시·군·구(또는 시·도, '서울시'처럼 줄인 시)인가. 정규식으로 '…시·…구'를 자르면
    '대구공공시설관리공단'이 '대구공공시'로 잘린다(12-06 점검): 주소에 있는 이름만 인정한다."""
    cands = [sigungu, sido, *(f"{x}시" for x in SIDO_SHORT.get(sido, ()))]
    return max((c for c in cands if c and re.search(r"(시|군|구)$", c) and body.startswith(c)), key=len, default="")


def parse(site_id: str, name: str, sido: str = "", sigungu: str = "") -> SiteName:
    raw = str(name or "")
    parens = [p for p in _PAREN.findall(raw) if not CORP.fullmatch(f"({p})")]
    body = _PAREN.sub(lambda m: " " if CORP.fullmatch(m.group(0)) is None else m.group(0), raw)
    m = CORP.search(body)
    if m and body[: m.start()].strip():  # '포스코㈜ 광양' · '한국남동발전㈜분당발전본부': 표기 앞이 회사
        company, branch = body[: m.start()], body[m.end():]
    elif not m and (muni := _own_muni(body.strip(), sido, sigungu)):  # 공공시설: 이름이 자기 주소의 시·군·구로 시작('양산시자원회수시설'). 시·군이 '회사', 시설 이름은 지점
        company, branch = muni, body.strip()[len(muni):]
    else:  # '㈜포스코 광양제철소' · '포스코 광양제철소': 표기 뒤 첫 조각이 회사
        rest = (body[m.end():] if m else body).strip()
        parts = rest.split(None, 1)
        company, branch = (parts[0], parts[1]) if len(parts) == 2 else (rest, "")
    company, branch = norm(company), norm(branch)
    clues: set[str] = set()
    for piece in [branch, *(norm(p) for p in parens if not p.strip().startswith("구"))]:
        if piece:
            clues.add(piece)
            core = _strip_tail(piece)
            if len(core) >= 2:
                clues.add(core)
    s = norm(sido)
    if s:
        clues |= {s, *SIDO_SHORT.get(s, ())}
    g = norm(sigungu)
    if g:
        clues.add(g)
        short = re.sub(r"(시|군|구)$", "", g)
        if len(short) >= 2:
            clues.add(short)
    return SiteName(str(site_id), raw, company or norm(raw), branch, clues, norm(raw))


SIDO_SHORT = {"서울특별시": ("서울",), "부산광역시": ("부산",), "대구광역시": ("대구",), "인천광역시": ("인천",), "광주광역시": ("광주",), "대전광역시": ("대전",),
              "울산광역시": ("울산",), "세종특별자치시": ("세종",), "경기도": ("경기",), "강원특별자치도": ("강원",), "강원도": ("강원",), "충청북도": ("충북",),
              "충청남도": ("충남",), "전북특별자치도": ("전북",), "전라북도": ("전북",), "전라남도": ("전남",), "경상북도": ("경북",), "경상남도": ("경남",),
              "제주특별자치도": ("제주",), "전남광주통합특별시": ("전남", "광주")}
COMMON_DF = 3  # 이 수 이상의 사업장 이름에 들어 있는 조각은 흔한 말(시설·업종 이름): 회사 단서로 쓰지 않는다(12-06 표본: '금산 폐기물처리시설' → 진천음성광역폐기물처리시설)
_NOISE = re.compile(r"굴뚝들?|사업장들?|전부|전체|모든|모두")


def match(text: str, sites: list[SiteName]) -> tuple[str, list[SiteName]]:
    """통째로 못 찾았을 때: 입력에서 회사 이름을 건지고, 여러 곳이면 나머지 조각(지역·지점 단서)으로 좁힌다.
    (방식, 후보). 방식: whole(통째로 포함) · company(회사 하나) · clue(단서로 좁힘) · many(좁히지 못함) · none(회사를 못 찾음 = 심한 오타)."""
    q = norm(_NOISE.sub(" ", text))
    if len(q) < 2:
        return "none", []
    whole = [s for s in sites if q in s.full]
    if whole:
        return "whole", whole
    pieces = [norm(p) for p in CORP.sub(" ", _NOISE.sub(" ", text)).split()]
    pieces = [p for p in pieces if len(p) >= 2] or [q]
    def generic(w: str) -> bool:  # 여러 회사 이름의 앞이 아닌 곳에 나오는 업종·시설 말('에너지'·'환경센터'). 이름 앞에 오는 브랜드('포스코')는 아니다
        return len({s.company for s in sites if w in s.full and not s.full.startswith(w)}) >= COMMON_DF

    common = {w for w in {*pieces, *(s.company for s in sites if s.company in q)} if generic(w)}
    places = set().union(*(s.clues for s in sites)) if sites else set()  # 지역·지점 말(광양·별내·안성…)

    def explained(x: str, s: SiteName) -> bool:
        return any(x in k or (len(k) >= 2 and k in x) for k in s.clues | {s.branch} if k)

    scored: list[tuple[int, int, SiteName]] = []  # (회사 점수 + 단서 점수, 단서 점수, 사업장)
    for s in sites:
        c = s.company
        if len(c) < 2:
            continue
        if c in q:  # 입력 안에 회사 이름 전체('광양포스코' ⊃ '포스코')
            host = next((p for p in pieces if c in p), q)
            left, others = host.replace(c, "", 1), [p for p in pieces if p != host]
            strong = c not in common and c not in places  # 업종 말('에너지')·지역 말('화성')인 회사 이름은 약한 근거
            comp = len(c) * 2 + 1
        else:  # 입력 조각이 회사 이름의 일부('하이닉스' ⊂ '에스케이하이닉스')
            hit = max((p for p in pieces if p in c), key=len, default="")
            if not hit:
                continue
            left, others = "", [p for p in pieces if p != hit]
            strong = hit == c or (hit not in common and hit not in places)
            comp = len(hit) * 2
        rest = [x for x in (left, *others) if len(x) >= 2]
        miss = [x for x in rest if not explained(x, s)]
        # 설명 안 되는 조각이 남으면: 같은 조각 안의 나머지('포스코퓨처앰'의 '퓨처앰')는 다른 이름의 오타, 약한 근거(흔한 말·지역 말)면 우연. 확정하지 않는다(12-06 표본)
        if miss and (not strong or left in miss):
            continue
        if not strong:
            comp //= 2  # 약한 근거는 회사 점수 절반('용인 환경센터'에서 '환경센터'가 용인시보다 앞서지 않게)
        clue = sum(max((min(len(x), len(k)) for k in s.clues | {s.branch} if k and (x in k or (len(k) >= 2 and k in x))), default=0) for x in rest if x not in miss)  # 실제로 맞은 단서 길이(더 구체적인 단서가 이긴다)
        scored.append((comp + clue, clue, s))
    if not scored:
        return "none", []
    top = max(x[0] for x in scored)
    found = [s for sc, _, s in scored if sc == top]
    if len(found) == 1:
        return ("clue" if any(cl for sc, cl, _ in scored if sc == top) else "company"), found
    return ("clue" if any(cl for sc, cl, _ in scored if sc == top) else "many"), found


# ── 대화·즐겨찾기와 잇기(12-06 결정 (가)) ──────────────────────────
# 규칙이 낸 후보 안에서만 쓴다(새 사업장을 끌어오지 않는다).
#  - 후보 중 이 대화에 나온 사업장이 하나뿐이면 그것으로 고른다(방금 다룬 대상).
#  - 즐겨찾기는 후보 맨 앞에만 둔다(그 순간 묻는 대상이 아닐 수 있다).
#  - 이름을 못 찾았으면(오타) 대화·즐겨찾기 사업장하고만 자모로 견줘 '혹시' 후보를 낸다(고르지 않는다).
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"
NEAR_MIN = 0.7  # 자모 닮음 하한(1 - 편집 거리/길이). 12-06 표본으로 정함


def jamo(text: str) -> str:
    out = []
    for ch in text:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out += [_CHO[c // 588], _JUNG[(c % 588) // 28]] + ([_JONG[c % 28]] if c % 28 else [])
        else:
            out.append(ch)
    return "".join(out)


def _lev(a: str, b: str) -> float:
    a, b = jamo(a), jamo(b)
    if not a or not b:
        return 0.0
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return 1 - prev[-1] / max(len(a), len(b))


def _sim(a: str, b: str) -> float:
    """자모 닮음. 같은 꼬리('…회수시설')를 뗀 앞부분이 절반 넘게 다르면 그 값으로 깎는다(흔한 시설 꼬리가 닮음을 부풀리지 않게, 12-06 표본)."""
    full = _lev(a, b)
    k = 0
    while k < min(len(a), len(b)) - 1 and a[-1 - k] == b[-1 - k]:
        k += 1
    if k >= 2:
        head = _lev(a[: len(a) - k], b[: len(b) - k])
        if head < 0.5:
            return min(full, head)
    return full


def _fit(text: str, s: SiteName) -> float:
    """입력 조각이 이 사업장 이름(회사·지점·단서)에 얼마나 닮았나: 조각마다 가장 닮은 말, 그중 가장 낮은 값."""
    pieces = [p for p in (norm(x) for x in CORP.sub(" ", _NOISE.sub(" ", text)).split()) if len(p) >= 2]
    words = {s.company, s.branch, s.full, *s.clues} - {""}
    return min((max(_sim(p, w) for w in words) for p in pieces), default=0.0)


def decide(candidates: list[str], recent: list[str], favorites: list[str], text: str = "", sites: dict[str, SiteName] | None = None) -> tuple[str | None, list[str]]:
    """(고른 사업장 id 또는 None, 순서를 바꾼 후보). 후보 중 대화에 나온 곳이 하나면 그것, 아니면 대화 → 즐겨찾기 → 나머지 순.
    입력에 회사 말고 다른 조각(지역·지점)이 있으면, 대화 속 사업장이 그 조각에 가장 닮았을 때만 고른다('푸평 사조씨피케이'에서 대화의 이천공장을 고르지 않게)."""
    conv = [c for c in candidates if c in recent]
    if len(conv) == 1:
        multi = len([p for p in CORP.sub(" ", _NOISE.sub(" ", text)).split() if len(norm(p)) >= 2]) > 1
        if not (multi and sites) or all(_fit(text, sites[conv[0]]) >= _fit(text, sites[c]) for c in candidates if c in sites):
            return conv[0], candidates
        return None, conv + [c for c in candidates if c not in conv]
    fav = [c for c in candidates if c in favorites and c not in conv]
    return None, conv + fav + [c for c in candidates if c not in conv and c not in fav]


def near(text: str, sites: list[SiteName]) -> list[SiteName]:
    """오타: 입력 조각마다 사업장의 회사·지점·단서 중 가장 닮은 것을 보고, 모든 조각이 닮았으면 후보(닮은 순). 대화·즐겨찾기 사업장 몇 곳에만 쓴다."""
    pieces = [p for p in (norm(x) for x in CORP.sub(" ", _NOISE.sub(" ", text)).split()) if len(p) >= 2]
    if not pieces:
        return []
    scored = []
    for s in sites:
        words = {s.company, s.branch, s.full, *s.clues} - {""}
        score = min(max(_sim(p, w) for w in words) for p in pieces)
        if score >= NEAR_MIN:
            scored.append((score, s))
    return [s for _, s in sorted(scored, key=lambda x: -x[0])]
