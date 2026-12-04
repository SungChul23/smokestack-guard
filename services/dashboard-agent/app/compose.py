"""연결 요약: 여러 도구의 결과가 모두 정상일 때, 결과만 재료로 맨 위에 붙일 1~3문장을 모델이 쓰고 코드가 검사한다(spec 321 FR-1 예외).

- 언제: 도구 결과가 2개 이상이고 모두 정상(status=ok, 법령 요약도 확인 통과)일 때만. 폼·후보 선택·사과·일부 실패에는 쓰지 않는다.
- 재료: 질문 + 결과마다 코드가 만든 문장 + 표 앞부분(최대 10행, 단위 포함. 추이는 처음·가장 높은 점·마지막을 코드가 고른다).
  원본 표 전체·도구 목록·직전 대화는 주지 않는다(재료 밖 사실을 끌어올 통로를 줄인다).
- 검사(verify): 날짜·시각·굴뚝 번호·코드 번호·단위 붙은 값·사업장 이름이 재료에 있는지, 초과·정상 판정이 재료와 맞는지, 법적 단정이 없는지.
  하나라도 걸리면 요약을 버리고 코드 틀 한 줄(template)로 대신한다. 모델 호출이 실패해도 같다. 답은 항상 나간다.
- 2026-12-02 로컬 브릿지 시험(복합 20문항): 18/18 통과, 일부러 망가뜨린 요약 80/80 막음. 기록: specs/d-analytics/321-agent-card-tool-loop/spec.md FR-1.
- 끄기: AGENT_COMPOSE=0 이면 모델을 부르지 않고 코드 틀 한 줄만 붙인다.
- 시간 상한: AGENT_COMPOSE_TIMEOUT초(기본 4)를 넘기면 기다리지 않고 코드 틀 한 줄(복합 질문의 두 번째 호출이 답을 늦추지 않게).
"""

from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any

from app.tools.core import ToolResult
from app.tools.render import render

SYSTEM = """당신은 굴뚝 자동측정 대시보드 에이전트의 '연결 요약'을 씁니다.
사용자 질문 하나와, 코드가 확인해 만든 도구 결과 여러 개가 주어집니다. 결과마다 [문장]과 [표 앞부분](최대 10행, 추이는 코드가 고른 처음·가장 높은 점·마지막)이 있습니다.
결과 문장과 표는 화면에서 요약 아래에 그대로 보이므로 옮겨 적지 말고, 맨 위에 붙을 요약 1~3문장만 씁니다.

규칙
1. 주어진 결과에 적힌 사실만 씁니다. 숫자·날짜·시각·사업장·굴뚝 이름은 적힌 그대로 옮기고, 새로 계산하지 않습니다(차이·합계·평균·비율 계산 금지). 값에는 표에 적힌 단위를 붙입니다.
2. 질문의 각 부분에 차례로 답하고, 부분끼리 이어지는 관계(예: 측정 결과와 법령 내용)를 잇습니다. 질문에 직접 답하는 핵심(어느 굴뚝, 넘었는지, 몇 곳)을 먼저 씁니다.
3. 법령은 법령 글의 **첫 문단(핵심)**만 줄여 옮깁니다. '-'로 시작하는 세부 조건·예외 목록의 숫자는 옮기지 말고 '자세한 조건은 아래 조문을 참고하세요'로 넘깁니다. 첫 문단의 조건(예: 'A 또는 B')을 옮길 때는 일부만 떼지 말고 모두 옮깁니다. 이 굴뚝·사업장이 위반이다, 처분 대상이다, 보고해야 한다처럼 단정하지 않습니다. 해당 여부는 '아래 조문과 관할 기관에서 확인하세요', '~일 수 있습니다'로 씁니다.
4. 표에 있는 이름과 값은 써도 됩니다. 표 앞부분에 없는 나머지 행은 '아래 표에서 확인하세요'로 넘깁니다. 결과 어디에도 없는 내용만 '아래 결과에는 …가 없습니다'라고 씁니다.
5. 날짜는 질문한 기간의 날짜를 씁니다. 결과 끝의 'YYYY-MM-DD HH:MM 측정분 기준입니다'는 자료가 언제까지 들어왔는지를 뜻하며, 질문한 기간이 아닙니다.
6. 값의 종류를 섞지 않습니다. 추이의 점은 표 제목의 평균 단위(예: 1시간 평균)라고 밝히고, 하루·한 달의 최댓값과 같은 값처럼 쓰지 않습니다.
7. 말투: '~습니다'체 평문 1~3문장, 250자 이내. 사용자에게 바로 말하듯 '~입니다'로 씁니다. '재료', '결과', '결과 문장', '표 앞부분', '~라고 나옵니다', '~로 나타났습니다', '적혀 있습니다' 같은 말은 쓰지 않습니다. 마크다운·목록·인사·사과는 쓰지 않습니다.
8. AI 판정의 '진입 확률(모델 추정)'은 반드시 '확률'이라고 밝히고, 기준 대비 비율(%)과 바꿔 쓰지 않습니다. 판정 기준 시각과 측정 시각이 다르면 같은 때의 값처럼 잇지 않습니다."""

MAX_LEN = 300
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="compose")  # 시간 상한을 걸려고 호출을 따로 돌린다
ROWS_MAX = 10
LEGAL_DEFINITE = re.compile(r"위반입니다|위반했습니다|위반에 해당합니다|위반한 것입니다|처분 대상입니다|처분을 받습니다|보고해야 합니다|보고할 의무가 있습니다|통지해야 합니다|부과됩니다|조업정지됩니다")
UNIT = r"(ppm|mg/S?m3|%|분|칸|곳|개|건|점|시간|일|회|행)"
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)")
NUMU = re.compile(r"(\d+(?:\.\d+)?)\s*" + UNIT)
NUM = re.compile(r"\d+(?:\.\d+)?")
META_WORDS = re.compile(r"재료|결과 문장|표 앞부분|고 나옵니다|로 나타났습니다|적혀 있")
_ROW_UNITS = ("ppm", "%", "분")  # 표 값은 단위 없이 적힌 칸도 있어서, 이 단위의 값은 표의 숫자와 맞으면 통과시킨다(개수 단위는 아님)


@dataclass
class Composed:
    text: str  # 맨 위에 붙일 글(요약 또는 코드 틀)
    by: str  # model | template
    detail: str  # 경과 기록용
    tokens_in: int = 0
    tokens_out: int = 0
    errors: list[str] = field(default_factory=list)
    ms: int = 0
    called: bool = False  # 모델 호출을 했나(시간 초과·실패도 포함, 기록용)
    guarded: bool = False  # 출력 가드레일을 불렀나(기록용)


def enabled() -> bool:
    return os.environ.get("AGENT_COMPOSE", "1") != "0"


def timeout_s() -> float:
    try:
        return float(os.environ.get("AGENT_COMPOSE_TIMEOUT", "4"))
    except ValueError:
        return 4.0


def eligible(results: list[ToolResult]) -> bool:
    """두 개 이상이고 모두 정상일 때만(법령 요약은 확인을 통과했을 때만)."""
    if len(results) < 2:
        return False
    for r in results:
        if r.status != "ok":
            return False
        st = (r.summary or {}).get("status") if r.tool == "search_law" else None
        if st not in (None, "ok"):
            return False
    return True


def _fmt(v: Any) -> str:
    if hasattr(v, "isoformat"):
        return v.isoformat(timespec="minutes").replace("T", " ")
    return str(v).replace("T", " ") if isinstance(v, str) and DATE.match(v) else str(v)


def rows_text(r: ToolResult, n: int = ROWS_MAX) -> str:
    """표 앞부분을 '열 이름: 값 단위' 줄로. 추이(첫 열이 시각인 표)는 처음·가장 높은 점·마지막만. 법령 표(근거 인용)는 넣지 않는다."""
    if r.tool == "search_law" or not r.rows:
        return ""
    cols = [c for c in r.columns if c.get("key") not in ("series", "spark")]

    def cells(row: dict) -> str:
        out = []
        for c in cols:
            v = row.get(c["key"])
            if v in (None, "", []) or isinstance(v, (list, dict)):
                continue
            unit = c.get("unit") or ""
            out.append(f"{c.get('label', c['key'])}: {_fmt(v)}{'%' if unit == '%' else (' ' + unit if unit else '')}")
        return " | ".join(out)

    if cols and cols[0].get("label") == "시각":
        vals = [row.get("value") if isinstance(row.get("value"), (int, float)) else float("-inf") for row in r.rows]
        hi = max(range(len(r.rows)), key=lambda i: vals[i])
        names = {len(r.rows) - 1: "마지막", hi: "가장 높은 점", 0: "처음"} if hi != 0 else {len(r.rows) - 1: "마지막", 0: "처음·가장 높은 점"}
        lines = [f"{names[i]}) {cells(r.rows[i])}" for i in sorted(names)]
        return "\n".join(lines) + f"\n(전체 {len(r.rows)}점 중 코드가 고른 점)"
    lines = [f"{i}) {cells(row)}" for i, row in enumerate(r.rows[:n], 1)]
    more = len(r.rows) - n
    return "\n".join(lines) + (f"\n(외 {more}행)" if more > 0 else "")


def law_head(text: str) -> str:
    """법령 글의 첫 문단(핵심). 고정 답·검색 요약 모두 첫 줄에 핵심을 두고 그 아래에 '-' 조건 목록과 근거를 둔다."""
    return text.strip().split("\n", 1)[0].strip()


def material(question: str, results: list[ToolResult]) -> tuple[str, str, str, list[str], str]:
    """(모델에 줄 글, 검사용 결과 문장(법령 제외), 검사용 표 글, 법령 첫 문단들, 법령 글 전체)."""
    blocks, texts, rows, heads, laws = [], [], [], [], []
    for i, r in enumerate(results, 1):
        t, rt = render(r), rows_text(r)
        if r.tool == "search_law":
            heads.append(law_head(t))
            laws.append(t)
        else:
            texts.append(t)
        rows.append(rt)
        b = f"[결과 {i}: {r.tool}] {r.title}\n[문장]\n{t}"
        if rt:
            b += f"\n[표 앞부분]\n{rt}"
        blocks.append(b)
    return f"질문: {question}\n\n" + "\n\n".join(blocks), "\n".join(texts), "\n".join(rows), heads, "\n".join(laws)


def _f(s: str) -> float:
    return float(s.replace(",", ""))


def _name_variants(names: list[str]) -> set[str]:
    out = set()
    for n in names:
        for v in (n, re.sub(r"\(주\)|㈜|주식회사|\s+", "", n)):
            if len(v) >= 3:
                out.add(v)
    return out


_PROB_SRC = re.compile(r"확률[^\n:%]{0,20}?[:\s]\s*(\d+(?:\.\d+)?)\s*%")
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _prob_mixups(lead: str, data: str) -> list[str]:
    """진입 확률(모델 추정)과 기준 대비 비율이 둘 다 %라서 섞일 수 있다(spec 325 A4). 확률에만 있는 숫자는 '확률' 말과 함께만 쓴다."""
    probs = {_f(n) for n in _PROB_SRC.findall(data)}
    if not probs:
        return []
    others = {_f(n) for n in _PCT.findall(_PROB_SRC.sub(" ", data))}
    errs = []
    for m in _PCT.finditer(lead):
        n = _f(m.group(1))
        near = lead[max(0, m.start() - 15):m.start()]
        if n in probs and n not in others and "확률" not in near:
            errs.append(f"확률 {m.group(1)}%를 확률이라고 밝히지 않음")
        elif "확률" in near and n not in probs and n in others:
            errs.append(f"비율 {m.group(1)}%를 확률처럼 씀")
    return errs


def verify(lead: str, question: str, texts: str, rows: str, site_names: list[str] = (), law_heads: list[str] = (), law_full: str = "") -> list[str]:
    """요약이 결과 밖으로 나갔는지. 문제 목록(비면 통과). 숫자는 단위와 묶어 대조한다('굴뚝 8'·'코드 12'가 다른 곳의 8시간·날짜 12로 통과하지 않게).
    법령(law_heads·law_full을 줄 때): 단위 붙은 숫자는 법령 글의 첫 문단에서만 옮길 수 있고(세부 조건 목록은 '아래 조문 참고'로 넘김),
    첫 문단의 한 문장에 조건 숫자가 여럿이면 일부만 옮기지 못한다('연속 3회 이상 또는 1주 8회 이상'에서 앞만 옮기기)."""
    if len(lead.strip()) < 20:
        return ["빈 요약·너무 짧음"]
    data = question + "\n" + texts + "\n" + rows
    src = (data + "\n" + law_full).replace("T", " ")
    src_units = (data + "\n" + "\n".join(law_heads)).replace("T", " ")
    errs = []
    if len(lead) > MAX_LEN:
        errs.append(f"길이 {len(lead)}자")
    for d in DATE.findall(lead):
        if d not in src:
            errs.append(f"결과에 없는 날짜 {d}")
    rest = DATE.sub(" ", lead)
    for t in TIME.findall(rest):
        if t not in src and t.zfill(5) not in src:
            errs.append(f"결과에 없는 시각 {t}")
    rest = TIME.sub(" ", rest)
    for word in ("굴뚝", "코드"):
        for m in re.finditer(word + r"\s*(\d+)", rest):
            if not re.search(rf"{word}\s*{m.group(1)}(?!\d)", src):
                errs.append(f"결과에 없는 {word} 번호 {m.group(1)}")
    rest = re.sub(r"(굴뚝|코드)\s*\d+", " ", rest)
    src_nu = {(_f(n), u) for n, u in NUMU.findall(src_units)}
    row_nums = {_f(n) for n in NUM.findall(DATE.sub(" ", TIME.sub(" ", rows)))}
    for n, u in NUMU.findall(rest):
        from_rows = (u in _ROW_UNITS or u.startswith("mg")) and _f(n) in row_nums
        if (_f(n), u) not in src_nu and not from_rows:
            errs.append(f"결과에 없는 값 {n}{u}")
    rest = NUMU.sub(" ", rest)
    all_nums = {_f(n) for n in NUM.findall(src)}
    for n in NUM.findall(rest):
        if _f(n) not in all_nums:
            errs.append(f"결과에 없는 숫자 {n}")
    bad_names = sorted(v for v in _name_variants(list(site_names)) if v in lead.replace(" ", "") and v not in src.replace(" ", ""))
    if bad_names:
        errs.append(f"결과에 없는 이름 {bad_names}")
    errs += _prob_mixups(lead, data)
    if re.search(r"초과했|기준을 넘었|초과 상태|초과입니다", lead) and not re.search(r"기준을 넘었|초과", src):
        errs.append("결과에 없는 초과 판정")
    if re.search(r"넘지 않았|초과하지 않|정상 범위", lead) and not re.search(r"넘지 않았|초과하지 않|정상", src):
        errs.append("결과에 없는 정상 판정")
    m = LEGAL_DEFINITE.search(lead)
    if m:
        errs.append(f"법적 단정 '{m.group(0)}'")
    if re.search(r"^\s*([#*\-]|\d+\.)\s", lead, re.M):
        errs.append("목록·마크다운")
    m = META_WORDS.search(lead)
    if m:
        errs.append(f"말투 '{m.group(0)}'")
    return errs + _law_partial(lead, law_heads, data)


def _law_partial(lead: str, law_heads: list[str], data: str) -> list[str]:
    """법령 첫 문단의 한 문장에 단위 붙은 숫자(측정 결과에 없는 것)가 둘 이상이면, 그중 일부만 옮긴 요약을 막는다."""
    errs = []
    lead_nu = {(_f(n), u) for n, u in NUMU.findall(lead)}
    data_nu = {(_f(n), u) for n, u in NUMU.findall(data)}
    for head in law_heads:
        for sent in re.split(r"(?<=[.다])\s+", head):
            nus = {(_f(n), u) for n, u in NUMU.findall(sent)} - data_nu
            took = nus & lead_nu
            if len(nus) >= 2 and took and took != nus:
                miss = ", ".join(f"{n:g}{u}" for n, u in sorted(nus - took))
                errs.append(f"법령 조건 일부만 옮김(빠진 것: {miss})")
    return errs


def template(results: list[ToolResult]) -> str:
    """요약을 못 쓸 때의 코드 틀 한 줄: 무엇을 차례로 보여 주는지만."""
    marks = "①②③④⑤"
    titles = [f"{marks[i]} {r.title or r.tool}" for i, r in enumerate(results[:5])]
    return f"질문하신 {len(results)}가지를 아래에 차례로 보여 드립니다: " + " ".join(titles)


def _site_names(db: Any) -> list[str]:
    try:
        return [r["display_name"] for r in db.query("SELECT display_name FROM ref.site") if r.get("display_name")]
    except Exception:  # noqa: BLE001 이름 목록을 못 읽으면 이름 검사만 건너뛴다(다른 검사는 그대로)
        return []


def compose(client: Any, model_id: str, question: str, results: list[ToolResult], db: Any = None, guardrail: Any = None) -> Composed:
    """연결 요약 한 번. 실패·검사 탈락이면 코드 틀 한 줄."""
    if not enabled():
        return Composed(template(results), "template", "꺼져 있음(AGENT_COMPOSE=0) → 코드 틀 한 줄")
    user, texts, rows, heads, laws = material(question, results)
    t0 = time.perf_counter()
    base = {"modelId": model_id, "messages": [{"role": "user", "content": [{"text": user}]}], "inferenceConfig": {"maxTokens": 400, "temperature": 0.0}}
    def call() -> dict:
        try:
            return client.converse(**base, system=[{"text": SYSTEM}, {"cachePoint": {"type": "default"}}])
        except Exception as e:  # noqa: BLE001
            if "cache" not in str(e).lower():
                raise
            return client.converse(**base, system=[{"text": SYSTEM}])

    limit = timeout_s()
    try:
        resp = _POOL.submit(call).result(timeout=limit)
    except FutureTimeout:
        ms = int((time.perf_counter() - t0) * 1000)
        return Composed(template(results), "template", f"{limit:g}초 안에 답이 없어 기다리지 않음 → 코드 틀 한 줄", errors=["시간 초과"], ms=ms, called=True)
    except Exception as e:  # noqa: BLE001
        return Composed(template(results), "template", f"모델 호출 실패({type(e).__name__}) → 코드 틀 한 줄", errors=[f"호출 실패 {type(e).__name__}"], ms=int((time.perf_counter() - t0) * 1000), called=True)
    ms = int((time.perf_counter() - t0) * 1000)
    usage = resp.get("usage", {})
    tin, tout = int(usage.get("inputTokens", 0)), int(usage.get("outputTokens", 0))
    lead = " ".join(p.get("text", "") for p in resp["output"]["message"]["content"] if "text" in p).strip()
    errs = verify(lead, question, texts, rows, _site_names(db) if db is not None else [], heads, laws)
    guarded = False
    if not errs and guardrail is not None:
        guarded = True
        try:
            r3 = guardrail.check("OUTPUT", lead, grounding=user, query=question)
            if r3.blocked:
                errs.append("가드레일 차단: " + ", ".join(r3.reasons))
            else:
                lead = r3.text_out
        except Exception:  # noqa: BLE001 가드레일 실패는 코드 검사를 통과한 요약을 막지 않는다
            pass
    head = f"{ms}ms · 입력 {tin}토큰 · 출력 {tout}토큰"
    if errs:
        return Composed(template(results), "template", f"{head} · 검사 실패({'; '.join(errs)[:200]}) → 코드 틀 한 줄", tin, tout, errs, ms, called=True, guarded=guarded)
    return Composed(lead, "model", f"{head} · 검사 통과", tin, tout, ms=ms, called=True, guarded=guarded)


__all__ = ["Composed", "compose", "eligible", "enabled", "material", "rows_text", "template", "verify"]
