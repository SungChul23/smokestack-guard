"""법령 원문(specs/d-analytics/319-agent-knowledge-intake/law/)을 서버가 쓰는 미리 찾은 발췌 파일로 굽는다.

  python scripts/build_law_excerpts.py            # app/law_data/law_excerpts.json 을 다시 만든다

서버 이미지에는 specs 폴더가 없어서, 조건형 법령 카드(조문·용어·배출허용기준·위반처분)가 검색 없이 원문을 쓰도록 여기서 미리 나눠 둔다.
- articles: 법령별 '제N조(의M)' → 조문 원문(부칙 제외)
- annexes: 법령별 '별표N(의M)' → 별표 원문(PDF 추출본은 표 열이 깨질 수 있다는 표시를 함께)
- terms: 정의 조항('…이란 …을 말한다')에서 뽑은 용어 → 뜻과 출처
- limits: 시행규칙 별표 8(배출허용기준)에서 물질별로 그 물질이 나오는 조각 + 표준산소농도 일반 조각
- penalty: 시행규칙 별표 36(행정처분기준)·시행령 별표 15(과태료)를 항목(1), 2) …)으로 나눈 조각
원문은 고치지 않는다(손질 없음). 파일 머리의 '[반입 기록 …]' 줄만 뺀다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SRC = HERE.parents[1] / "specs" / "d-analytics" / "319-agent-knowledge-intake" / "law"
OUT = HERE / "app" / "law_data" / "law_excerpts.json"

LAWS = {
    "act": ("대기환경보전법", "대기환경보전법_본문_2026-11-12시행.txt"),
    "decree": ("대기환경보전법 시행령", "대기환경보전법_시행령_본문_2026-11-12시행.txt"),
    "rule": ("대기환경보전법 시행규칙", "대기환경보전법_시행규칙_본문_2026-11-12시행.txt"),
    "center": ("굴뚝 원격감시체계 관제센터의 기능 및 운영 등에 관한 규정", "관제센터고시_본문_2025-64호_2025-12-29시행.txt"),
    "notice": ("환경측정기기의 형식승인·정도검사 등에 관한 고시", "행정규칙/형식승인_정도검사고시.txt"),
    "fee": ("가격변동지수 및 부과금 산정지수 고시", "행정규칙/가격변동지수_2026부과금산정지수고시.txt"),
}
ANNEX_DIRS = {"rule": "시행규칙_별표_2026-11-12시행판", "decree": "시행령_별표_2026-11-12시행판"}
ANNEX_EXTRA = {
    ("rule", "별표8"): "별표8_배출허용기준_PDF추출_2026-11-04개정.txt",
    ("rule", "별표11"): "시행규칙_별표11_자가측정_2026-07-15개정표시_PDF추출.txt",
    ("center", "별표1"): "관제센터고시_별표1_무효자료선별기준_PDF추출.txt",
    ("center", "별표2"): "관제센터고시_별표2_실시간공개자료처리요령_PDF추출.txt",
}
POLLUTANTS = {"nox": ["질소산화물"], "sox": ["황산화물"], "dust": ["먼지"], "hcl": ["염화수소"], "hf": ["불화수소"], "nh3": ["암모니아"], "co": ["일산화탄소"]}
ARTICLE = re.compile(r"^\s*(제\d+조(?:의\d+)?)\(([^)]*)\)", re.M)
EFFECTIVE = re.compile(r"\[시행\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.\]")
REVISED = re.compile(r"<개정\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.")
TERM = re.compile(r'^\s*\d+\.\s*["“]([^"”]{1,30})["”](?:이란|란)\s*(.+)$', re.M)


def body(path: Path) -> str:
    t = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if t.startswith("[반입 기록"):
        t = t.split("[반입 기록 끝]", 1)[-1]
    return t.strip("\n")


def effective_of(text: str) -> str | None:
    m = EFFECTIVE.search(text) or REVISED.search(text)
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def annex_effective(text: str) -> str | None:
    """별표의 날짜: 맨 위 제목 줄의 <개정 …>(본문 속 다른 날짜보다 먼저). 없으면 본문에서 찾는다."""
    m = REVISED.search(text[:600])
    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else effective_of(text)


def articles(text: str) -> dict[str, dict]:
    cut = re.search(r"^\s*부\s*칙", text, re.M)
    main = text[: cut.start()] if cut else text
    heads = list(ARTICLE.finditer(main))
    out: dict[str, dict] = {}
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(main)
        key = h.group(1)
        if key in out:  # 같은 번호가 두 번 나오면 처음 것(본문)을 쓴다
            continue
        out[key] = {"title": h.group(2), "text": main[h.start():end].strip()}
    return out


def annex_key(name: str) -> str | None:
    m = re.match(r"별표(\d+(?:의\d+)?)", name)
    return f"별표{m.group(1)}" if m else None


def chunks(text: str, size: int = 1200) -> list[str]:
    """빈 줄·쪽 표시로 나눈 뒤 너무 긴 덩어리는 줄 단위로 자른다."""
    parts = [p.strip() for p in re.split(r"\n\s*\n|=====\s*PAGE\s*\d+\s*=====", text) if p.strip()]
    out = []
    for p in parts:
        buf = ""
        for line in p.split("\n"):
            if len(buf) + len(line) > size and buf:
                out.append(buf.strip())
                buf = ""
            buf += line + "\n"
        if buf.strip():
            out.append(buf.strip())
    return out


# 쪽 경계에서 끊긴 항목 이름(12-07 검토: 별표 36 7호 가)). PDF 표에서 이름 칸의 마지막 줄이 다음 쪽 머리로 넘어가
# '가) … 특별 / 법 제33조 … / 개선명령×3 조업정지 / ===== PAGE 2 ===== / 대책지역 외에 있는 사업장인 경우 / 나) …'가 되어
# 밖 사업장의 처분 값이 이름 앞에, 이름 뒤에는 나)(안)의 값이 왔다 → 모델이 밖 사업장에 안 기준을 답했다.
# 이름이 '경우'로 끝나지 않고, 가운데가 근거 조항·처분 값 줄뿐이고, 다음 쪽 첫 줄이 '…경우'로 끝날 때만 이름 뒤로 옮긴다(원문 파일은 손대지 않는다).
PAGE_SPLIT = re.compile(
    r"(?P<name>\n[ \t]*[가-하]\)[^\n]*?[^\n경우])\n"
    r"(?P<mid>(?:(?:법\s*제\d+조[^\n]*|(?:개선명령|조업정지|허가취소|폐쇄|경고|또는|사용중지|영업정지|등록취소|\d+개월|\s)+)\n)+)"
    r"=====\s*PAGE\s*\d+\s*=====\n(?P<cont>[가-힣][^\n]*경우)\n"
)


def join_page_split(text: str) -> str:
    return PAGE_SPLIT.sub(lambda m: m["name"] + m["cont"] + "\n" + m["mid"], text)


def items(text: str) -> list[dict]:
    """별표 36·15를 항목으로: '1)', '가.', '1.' 로 시작하는 줄에서 나눈다. 위 단계 제목(가. …)을 붙여 둔다."""
    lines = text.split("\n")
    out, cur, parent = [], [], ""
    for line in lines:
        s = line.strip()
        top = re.match(r"^[가-하]\.\s", s)
        sub = re.match(r"^\d+\)", s)
        if (top or sub) and cur:
            out.append({"parent": parent, "text": "\n".join(cur).strip()})
            cur = []
        if top:
            parent = s[:60]
        cur.append(line)
    if cur:
        out.append({"parent": parent, "text": "\n".join(cur).strip()})
    return [x for x in out if len(x["text"]) > 10]


NL = chr(10)


def _is_head(lines: list[str], i: int) -> bool:
    """물질 제목 줄: 한글만 2~10자이고 다음 줄이 '(NO2로서)'·'(ppm)'·'(㎎/S㎥)' 같은 물질·단위 표시다.
    ('내연기관'처럼 시설 이름만 있는 줄을 제목으로 보면 물질 덩어리가 중간에서 끊긴다)"""
    s = lines[i].strip()
    nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
    return bool(re.fullmatch(r"[가-힣]{2,10}", s)) and bool(re.match(r"^\((?:[^()]*로서|ppm|㎎/S㎥|mg/Sm3)\)", nxt))


def _note1(cur: str) -> list[str]:
    """현행 비고 1(배출허용기준란의 ( )는 표준산소농도…)."""
    m = re.search(r"비고\.?\s*\n\s*1\.\s*배출허용기준란의.*?(?=\n\s*2\.\s)", cur, re.S)
    return [m.group(0).strip()] if m else []


def _blocks(lines: list[str], heads: list[int], cands: list[str]) -> list[str]:
    """물질 제목부터 다음 제목 전까지를 하위 항목(1) 2) …)으로 잘라, 조각마다 물질 이름·(…로서) 줄을 붙인다."""
    for i in heads:
        if lines[i].strip() in cands:
            end = next((j for j in heads if j > i), len(lines))
            blk = lines[i:end]
            title, body = NL.join(blk[:2]), blk[2:]
            subs, buf = [], []
            for line in body:
                if re.match(r"^\s*\d+\)", line) and buf:
                    subs.append(title + NL + NL.join(buf).strip())
                    buf = []
                buf.append(line)
            if buf:
                subs.append(title + NL + NL.join(buf).strip())
            return [x for x in subs if len(x) > len(title) + 5]
    return []


def main() -> None:
    data: dict = {"source": "specs/d-analytics/319-agent-knowledge-intake/law (손질 없음)", "laws": {}, "terms": [], "limits": {}, "penalty": []}
    for key, (name, file) in LAWS.items():
        p = SRC / file
        if not p.exists():
            continue
        t = body(p)
        data["laws"][key] = {"name": name, "file": file, "effective": effective_of(t), "articles": articles(t), "annexes": {}}
        heads = [(h.start(), h.group(1)) for h in ARTICLE.finditer(t)]
        for m in TERM.finditer(t):
            art = next((a for pos, a in reversed(heads) if pos <= m.start()), "")  # 정의가 들어 있는 조문(보통 제2조)
            data["terms"].append({"term": m.group(1).strip(), "text": m.group(0).strip(), "law": name, "law_key": key, "article": art})
    for key, folder in ANNEX_DIRS.items():
        for f in sorted((SRC / folder).glob("별표*.txt")):
            ak = annex_key(f.stem)
            if ak and key in data["laws"]:
                t = body(f)
                data["laws"][key]["annexes"][ak] = {"title": f.stem, "file": f"{folder}/{f.name}", "effective": annex_effective(t), "text": t, "pdf": "PDF" in t[:400] or "pypdf" in f.read_text(encoding="utf-8")[:600]}
    for (key, ak), file in ANNEX_EXTRA.items():
        p = SRC / file
        if p.exists() and key in data["laws"]:
            t = body(p)
            data["laws"][key]["annexes"][ak] = {"title": p.stem, "file": file, "effective": annex_effective(t), "text": t, "pdf": True}
    # 배출허용기준: 시행규칙 별표 8의 '2. 2020년 1월 1일부터 적용되는 배출허용기준'(현행)만 쓴다('1.'은 2019년까지의 옛 기준).
    # 물질 제목 줄(예: '질소산화물' 다음 줄 '(NO2로서)')부터 다음 물질 제목 전까지를 그 물질의 덩어리로, 하위 항목(1) 2) …)으로 잘라 둔다.
    # 일반 조각은 현행 비고 1(표준산소농도)이다.
    b8 = data["laws"]["rule"]["annexes"]["별표8"]["text"]
    start = b8.find("2. 2020년 1월 1일부터 적용되는 배출허용기준")
    cur = b8[start:] if start >= 0 else b8
    lines = cur.split(NL)
    general = _note1(cur)
    names = {"nox": ["질소산화물"], "sox": ["황산화물"], "dust": ["먼지"], "hcl": ["염화수소"], "hf": ["불소화합물", "불화수소"], "nh3": ["암모니아"], "co": ["일산화탄소"]}
    heads = [i for i in range(len(lines)) if _is_head(lines, i)]
    for pol, cands in names.items():
        data["limits"][pol] = {"chunks": _blocks(lines, heads, cands), "general": general}
    # 위반·처분: 시행규칙 별표 36(행정처분) + 시행령 별표 15(과태료)
    for key, ak, label in (("rule", "별표36", "대기환경보전법 시행규칙 별표 36 행정처분기준"), ("decree", "별표15", "대기환경보전법 시행령 별표 15 과태료의 부과기준")):
        a = data["laws"][key]["annexes"].get(ak)
        if a:
            a["text"] = join_page_split(a["text"])  # 조문 보기(law_text)도 같은 글을 본다
            for it in items(a["text"]):
                data["penalty"].append({**it, "source": label, "file": a["file"]})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    n_art = sum(len(v["articles"]) for v in data["laws"].values())
    n_ann = sum(len(v["annexes"]) for v in data["laws"].values())
    print(f"조문 {n_art} · 별표 {n_ann} · 용어 {len(data['terms'])} · 처분 항목 {len(data['penalty'])} · {OUT.stat().st_size // 1024}KB")


if __name__ == "__main__":
    main()
