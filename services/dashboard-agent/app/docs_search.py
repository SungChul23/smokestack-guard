"""법령·문서 검색: A의 지식 기반(spec 016)에서 찾고, 찾은 조각만으로 요약한다.

- 지식 기반 `tms-rag-docs`: 임베딩은 Titan Text Embeddings V2(1024차원), 벡터 저장소는 OpenSearch `rag-docs`.
  임베딩과 HYBRID(벡터 + 키워드) 검색은 `Retrieve` API가 서버 쪽에서 하므로 여기서 따로 임베딩하지 않는다.
- 검색 규칙(지목 문서 필터, 줄 번갈아 합치기)은 A의 `rag_query.py`를 고치지 않고 쓴다(`app/rag_query.py`는 services/rag-docs의 복사본).
- **구판은 쓰지 않는다.** 우리 자료에는 과거가 없어 구판 업무편람(2024.12)을 근거로 삼지 않는다 → 검색을 효력 `현행`으로만 한다.
- 요약은 모델이 쓰되 숫자·인용 번호는 코드가 근거에서 확인한다. 확인에 실패하면 요약 없이 찾은 조각(출처)만 보여 준다.
- 출처 줄은 모델이 아니라 코드가 이름표(법령명·시행일·효력·쪽)로 붙인다.
- 켜는 법: 기본 자동. SSM `/tms/app/config/rag-knowledge-base-id`를 읽고 `Retrieve`가 되면 켠다(운영 서버). 권한이 없는 PC는 꺼진 채 계속한다.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

from app import law_docs
from app import rag_query as rq

log = logging.getLogger("agent")

SSM_KB_ID = "/tms/app/config/rag-knowledge-base-id"
CURRENT = ["현행"]  # 구판을 피한다
TOP = 8  # 검색 조각 수(12-08: 4 → 8. 법령 24문항 확인에서 4개면 5~7등의 정답 조각 3개가 빠졌다). 길이는 아래 CAP_CHARS로 막는다
CAP_CHARS = 8000  # 근거 글자 상한(12-08). 넘으면 조각 안을 자르지 않고 순위 낮은 조각부터 뺀다(잘못 자르면 답이 빠진다)
ANNEX_TOP = 4  # 상황 지도의 별표: 그 문서 안 검색 상위 몇 개(12-11: 2 → 4)
FETCH = 10  # 문서를 지목하지 않은 질문은 10개를 받아 문서별로 골고루 5개를 쓴다(아래 diversify_hits)
POLLUTANT_KO = {"nox": "질소산화물", "sox": "황산화물", "dust": "먼지", "hcl": "염화수소", "hf": "불화수소", "nh3": "암모니아", "co": "일산화탄소"}
DIVERSIFY = os.environ.get("DOCS_DIVERSIFY", "0") == "1"  # 기본 꺼짐. 1이면 켠다. 요약 품질 비교(2026-11-27, 질문 10개)에서 정답 문서 포함은 늘었지만 요약이 더 좋아진다는 근거가 없어(3/10 악화) 켜지 않는다.
PER_DOC = int(os.environ.get("DOCS_DIVERSIFY_PER_DOC", "1"))  # 문서별로 앞에서 몇 개까지 먼저 쓰는지(1: 가장 고르게, 2: 덜 바꿈)
_NUMTOK = re.compile(r"\d+(?:[.,]\d+)*")
def search_text(query: str, question: str = "", pollutant: str | None = None) -> str:
    """검색어 = 모델이 쓴 말 + 사용자 질문 + 물질 이름. 사용자 질문의 상황 말이 모델 검색어에서 빠지는 일을 막는다(12-06).
    12-08: 질문 낱말을 보고 법령 용어를 덧붙이던 목록(LAW_TERMS·ASK_TERMS)을 지웠다 — 상황은 situation(상황 지도), 용어는 법령 Agent가 검색어에 쓴다."""
    return " ".join(dict.fromkeys(x for x in (query, question if question and question not in query else "", POLLUTANT_KO.get(pollutant or "", "")) if x))


class DocTarget(rq.Target):
    """법령 Agent가 고른 문서 하나(doc_id로 거른다). rag_query의 지목(Target)과 같은 모양이라 retrieve에 그대로 넘긴다."""

    def __init__(self, doc_id: str) -> None:
        super().__init__(None, doc_id)

    def filter(self) -> dict:
        return {"equals": {"key": "doc_id", "value": self.part}}

    def label(self) -> str:
        return self.part


# 질문에 답하는 요약(12-06): 근거를 정리하지 말고 질문에 답한다. 장식 없이 문장으로. 근거 밖은 단정하지 않는다
ANSWER_PROMPT = """너는 굴뚝 원격감시(TMS)·대기환경 법령 안내 도우미다. 아래 [근거]로 [질문]에 답한다.
[질문] 대신 [사용자 질문]이 오면 사용자가 한 말 중 법령에 관한 부분에 답한다. 측정값·굴뚝 순위처럼 법령이 아닌 부분은 다른 곳에서 답하므로 쓰지 않는다.
[검색에 쓴 말]은 근거를 찾을 때 쓴 말이라 사용자가 묻지 않은 것이 섞일 수 있다. 사용자가 묻지 않은 것(기한·금액 등)을 답의 중심에 두지 않는다.
[지난 대화]는 '그건'·'걔네'·'그럼'처럼 앞을 가리키는 말이 무엇인지 풀 때만 쓴다.

답하는 법:
- 첫 문장은 질문에 대한 직접 답이다(무엇을 받는지·해야 하는지·얼마·언제·어떻게 처리되는지). 근거를 소개하거나 '찾지 못했다'로 시작하지 않는다.
- 다음 2~4문장에 그 답을 받치는 조건·절차·예외를 쓴다. 질문과 관련 없는 근거 항목(다른 위반 유형·다른 대상·다른 물질)은 쓰지 않는다.
- 근거의 표가 구간마다 다른 값을 정하고 질문이 그 값을 물으면 구간을 하나도 빼지 않고 적는다('등'으로 줄이지 않는다).
- 이 서비스에서 '측정기기'는 굴뚝배출가스자동측정기다. 질문이 기기 종류를 말하지 않으면 근거의 표에서 그 기기의 행만 읽는다.
- 배출허용기준의 농도 값(ppm·mg)을 묻는데 시설을 말하지 않으면 시설 종류·연료·설치 시기마다 다르다고 먼저 답하고 예를 한두 개만 든 뒤, 시설 종류나 굴뚝 이름을 알려 달라고 쓴다(굴뚝마다 적용되는 기준은 측정 자료에 있다). 부과계수·처분·벌칙처럼 시설과 관계없이 정해진 것은 되묻지 않고 근거대로 답한다.
- 벌금·과태료·부과금·행정처분은 서로 다른 제도다. 질문의 말과 근거의 제도가 다르면 근거의 이름으로 답한다.
- 제목·목록 기호·굵은 글씨·구분선을 쓰지 않는다. 문장으로만 쓴다.
- 모든 문장은 합쇼체(~습니다·~입니다)로 끝낸다. '아니다'·'~한다'·'~이다'로 끝내지 않는다(예: '아닙니다.', '받습니다.').
- 각 문장 끝에 근거 번호를 [1]처럼 붙인다. 번호는 [근거]의 번호 그대로. 출처 목록은 쓰지 않는다(시스템이 붙인다).
- 근거에 없는 숫자·조문은 만들지 않는다. 근거에 없는 것을 '없다'고 단정하지 않는다. 질문의 일부가 근거에 없으면 마지막 한 문장으로 '찾은 근거에서는 확인되지 않습니다'라고만 쓴다.
- 같은 번호의 별표라도 법령(시행령·시행규칙·고시)이 다르면 다른 문서다. 효력이 '구판'인 근거는 '구판 업무편람에 따르면'이라고 밝힌다.
- 머리말 주의에 '부과금 숫자 인용 금지'가 있으면 그 근거의 금액·지수 숫자는 쓰지 않는다."""
ANSWER_MAX_TOKENS = 900  # 600은 11항목 목록(관제센터 별표 1)이 중간에 잘렸다(12-11 실측 #4)
_CITE = re.compile(r"\[(\d+)\]")


@dataclass
class DocAnswer:
    status: str  # ok · empty(근거를 못 찾음) · unverified(숫자·인용을 근거에서 확인하지 못해 요약을 버림)
    summary: str = ""  # 모델이 쓴 요약(코드가 숫자·인용을 확인한 것)
    rows: list[dict[str, Any]] = field(default_factory=list)  # 근거 표: n·source·pages·excerpt
    context: str = ""  # 근거 전문(출력 가드레일의 근거 확인에 넘긴다)
    notes: list[str] = field(default_factory=list)
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    n_hits: int = 0
    ms: int = 0


def _canon(token: str) -> str:
    t = token.replace(",", "")
    return str(int(t)) if t.isdigit() else t  # 01 → 1, 1,500 → 1500


def unsupported_numbers(summary: str, context: str) -> list[str]:
    """요약에 있는데 근거에 없는 숫자. 숫자 단위로 비교한다(부분 문자열이면 '5'가 '2025' 안에 들어 있어 통과한다).
    인용 번호([1])는 근거 번호라 양쪽에서 뺀다."""
    have = {_canon(m) for m in _NUMTOK.findall(_CITE.sub("", context))}
    return [m for m in _NUMTOK.findall(_CITE.sub("", summary)) if _canon(m) not in have]


_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)")


_FACT = re.compile(r"\[기준 대비[^\]]*\]")


def asked_percents(question: str) -> str:
    """질문이 말한 %는 요약이 되풀이해도 된다(12-10: '268%면'의 268을 근거에 없는 숫자로 보고 맞는 요약을 버렸다). 금액·기한은 근거에 있어야 한다.
    코드가 계산해 질문에 붙인 사실(over_rate)의 숫자도 된다."""
    return " ".join([*_PCT.findall(question), *_FACT.findall(question)])


def ask_text(question: str) -> str:
    """요약 모델에 줄 질문 부분. 사용자 질문·지난 대화·검색어를 나눠 받았으면(search의 asked) 그대로, 아니면 [질문] 한 칸."""
    return question if question.startswith(("[지난 대화]", "[사용자 질문]")) else f"[질문]\n{question}"


# 시행령 별표 4 초과부과금 산정기준의 배출허용기준 초과율별 부과계수(물질마다 같다). 시험이 원문 사본과 대조한다
OVER_RATE_BANDS = [(0, 20, "1.2"), (20, 40, "1.56"), (40, 80, "1.92"), (80, 100, "2.28"), (100, 200, "3.0"), (200, 300, "4.2"), (300, 400, "4.8"), (400, None, "5.4")]


def _band(over: float) -> str:
    for lo, hi, k in OVER_RATE_BANDS:
        if hi is None or over < hi:
            name = f"{hi}% 미만" if lo == 0 else (f"{lo}% 이상" if hi is None else f"{lo}% 이상 {hi}% 미만")
            return f"시행령 별표 4의 초과율별 부과계수 구간 '{name}'(계수 {k})에 든다"
    return ""


def over_rate(ratio_pct: float) -> str:
    """기준 대비 % → 초과율(시행령 별표 4 비고 1: (배출농도 - 기준) ÷ 기준 × 100). 모델이 계산하지 않게 한다."""
    if ratio_pct <= 100:  # 정확히 100%는 초과(12-10 결정)지만 초과율은 0%라 계수 구간의 첫 칸이다
        return f"[기준 대비 {ratio_pct:g}%는 배출허용기준 초과율 0%이고, {_band(0)}]" if ratio_pct == 100 else f"[기준 대비 {ratio_pct:g}%는 배출허용기준을 넘지 않은 값이다]"
    over = round(ratio_pct - 100, 2)
    return f"[기준 대비 {ratio_pct:g}%는 배출허용기준 초과율 {over:g}%이고, {_band(over)}]"  # 넓은 표에서 열을 밀려 읽었다(12-11 실측 #18: 4.2라 했다가 3.0)


def bad_citations(summary: str, n_hits: int) -> list[str]:
    return [c for c in _CITE.findall(summary) if not 1 <= int(c) <= n_hits]


def diversify_hits(hits: list[rq.Hit], keep: int = TOP, per_doc: int = 1) -> list[rq.Hit]:
    """같은 문서의 조각이 상위를 독점하지 못하게, 문서별로 앞에서 per_doc개씩을 먼저 보여 주고 나머지는 뒤로 보낸 다음 keep개만 쓴다.

    시행규칙 별표처럼 조각이 아주 많은 문서가 상위를 채워 다른 문서(시행령·고시)의 근거가 밀려나는 문제를 줄인다.
    저장된 평가(로컬 kb_eval, 126개 질문·정답 문서 기준): 5위 안에 정답 문서가 들어간 비율 95% → 98%. 답의 품질을 직접 재지는 않았다.
    """
    seen: dict[str, int] = {}
    front: list[rq.Hit] = []
    back: list[rq.Hit] = []
    for h in hits:
        key = str(h.meta.get("law_name") or h.meta.get("title_ko") or h.uri)
        seen[key] = seen.get(key, 0) + 1
        (front if seen[key] <= per_doc else back).append(h)
    out = (front + back)[:keep]
    for n, h in enumerate(out, start=1):
        h.rank = n
    return out


def _rows(hits: list[rq.Hit]) -> list[dict[str, Any]]:
    out = []
    for h in hits:
        body = " ".join(h.text.split())
        out.append({"n": h.rank, "source": h.cite(), "pages": h.pages, "excerpt": body[:160] + ("…" if len(body) > 160 else ""), "url": law_docs.link(h.meta.get("doc_id"))})
    return out


def _answer(br: Any, result: rq.Result, model: str | None = None) -> dict:
    """질문에 답하는 요약 한 번(rag_query.answer와 같은 모양, 지시문만 ANSWER_PROMPT). 반환: text·model·tokens_in·tokens_out."""
    mid = rq.resolve_model(model)
    resp = br.converse(modelId=mid, system=[{"text": ANSWER_PROMPT}],
                       messages=[{"role": "user", "content": [{"text": f"[근거]\n{rq.context_block(result.hits)}\n\n{ask_text(result.question)}"}]}],
                       inferenceConfig={"maxTokens": ANSWER_MAX_TOKENS, "temperature": 0})
    text = rq._TRAILING_SOURCES.sub("", "".join(c.get("text", "") for c in resp["output"]["message"]["content"]))
    usage = resp.get("usage", {})
    return {"text": text, "model": mid, "tokens_in": usage.get("inputTokens", 0), "tokens_out": usage.get("outputTokens", 0)}


class DocSearch:
    """rt = bedrock-agent-runtime(Retrieve), br = bedrock-runtime(요약). 둘 다 밖에서 받는다(시험에서 가짜를 넣는다)."""

    def __init__(self, rt: Any, br: Any, kb_id: str, model: str | None = None, top: int = TOP) -> None:
        self.rt, self.br, self.kb_id, self.model, self.top = rt, br, kb_id, model, top

    def search(self, query: str, pollutant: str | None = None, question: str = "", docs: list[str] | None = None,
               situations: list[str] | None = None, asked: str = "", history: str = "", sanctions: list[str] | None = None) -> DocAnswer:
        """docs: 법령 Agent가 [문서 목록]에서 고른 문서 id(최대 3, 그 문서를 먼저 찾는 힌트). situations: 상황 지도(app/law_situations).
        근거 = 상황의 원문 마디 + 그 별표 안 검색 + 일반 검색. 상황이 넣은 문서의 일반 검색 조각은 뺀다(같은 문서의 긴 조각이 겹친다),
        글자 상한(CAP_CHARS)을 넘으면 순위 낮은 조각부터 뺀다(12-08 규칙 ①③)."""
        from app import law_situations

        t0 = time.perf_counter()
        text = search_text(query, question, pollutant)
        known = set(law_docs.ids())
        picked = [DocTarget(d) for d in (docs or []) if d in known][:3]
        targets = picked or rq.find_targets(f"{question} {query}")  # 고른 문서가 없으면 질문이 "시행령 별표 8"처럼 지목했는지
        mapped, annex = law_situations.local_hits([s for s in (situations or []) if isinstance(s, str)][:2], sanctions)
        for d in annex:
            mapped += [rq._hit(r, "situation") for r in rq._one(self.rt, self.kb_id, text, ANNEX_TOP, rq._and([DocTarget(d).filter(), rq.status_filter(CURRENT)]))]
        spread = not targets and DIVERSIFY  # 문서를 지목했으면 그 문서의 조각을 그대로 쓴다
        res = rq.retrieve(self.rt, self.kb_id, text, top=FETCH if spread else self.top, statuses=CURRENT, targets=targets)
        if spread:
            res.hits = diversify_hits(res.hits, keep=self.top, per_doc=PER_DOC)
        mapped_docs = {h.doc_id for h in mapped}
        searched = [h for h in res.hits[: self.top] if h.doc_id not in mapped_docs]  # 규칙 ①
        # 규칙 ④(12-11): 사용자가 이름을 말한(또는 법령 Agent가 고른) 문서의 조각은 상황 근거보다 먼저 넣는다(상한은 같이 센다).
        # 상황을 잘못 고르면 그 별표 조각이 상한을 채워 '시행령 별표 15'처럼 지목한 문서가 밀려났다(12-11 브리핑 #23)
        named = [h for h in searched if h.target]
        rest = [h for h in searched if not h.target]
        hits, seen, total = [], set(), 0
        for h in named + mapped + rest:  # 규칙 ③: 상황 마디·그 별표는 늘 넣고, 일반 검색 조각은 상한 안에서만(12-08 측정: 8.5천 자 별표 3이 상한에 걸려 빠졌다)
            if h.text in seen or (h.target != "situation" and hits and total + len(h.text) > CAP_CHARS):
                continue
            seen.add(h.text)
            hits.append(h)
            total += len(h.text)
        res.hits = hits
        for n, h in enumerate(res.hits, start=1):
            h.rank = n
        ans = DocAnswer("empty", n_hits=len(res.hits))
        if not res.hits:
            ans.notes.append("현행 법령·고시에서 관련 근거를 찾지 못했습니다.")
            ans.ms = int((time.perf_counter() - t0) * 1000)
            return ans
        # 요약 모델에는 사용자의 말을 주되, 후속 질문("그럼 먼지는?")이면 모델이 문맥을 풀어 쓴 검색어도 함께 준다
        res.question = f"{question} (검색어: {query})" if question and query not in question else (question or text)
        if asked:  # 사용자가 한 말을 따로 받았으면(반복형 에이전트) 검색어가 아니라 그 말에 답하게 나눠 준다(12-11 실측: 검색어의 '신고 기한'에 답함)
            res.question = "\n\n".join(x for x in (f"[지난 대화]\n{history}" if history else "", f"[사용자 질문]\n{asked}", f"[검색에 쓴 말]\n{res.question}") if x)
        return self._summarize(res, ans, t0)

    def answer_excerpts(self, hits: list[rq.Hit], question: str) -> DocAnswer:
        """검색 없이, 미리 찾아 둔 원문 조각만 근거로 요약한다(조건형 법령 카드, app/tools/law_excerpts.py). 검사는 search와 같다."""
        t0 = time.perf_counter()
        ans = DocAnswer("empty", n_hits=len(hits))
        if not hits:
            ans.notes.append("미리 찾아 둔 원문 조각이 없습니다.")
            return ans
        return self._summarize(rq.Result(question=question, targets=[], hits=hits), ans, t0)

    def _summarize(self, res: rq.Result, ans: DocAnswer, t0: float) -> DocAnswer:
        """근거 조각 → 요약 → 숫자·인용 번호를 근거에서 확인(못 하면 요약을 버리고 근거만)."""
        ans.rows, ans.context = _rows(res.hits), rq.context_block(res.hits)
        out = _answer(self.br, res, self.model)
        ans.summary, ans.model, ans.tokens_in, ans.tokens_out = out["text"].strip(), out["model"], out["tokens_in"], out["tokens_out"]
        ans.summary = ans.summary.replace("아니습니다", "아닙니다")  # 합쇼체 지시 뒤 '아니다'를 '아니습니다'로 잘못 바꿈(12-07 측정)
        bad_n, bad_c = unsupported_numbers(ans.summary, f"{ans.context}\n{asked_percents(res.question)}"), bad_citations(ans.summary, len(res.hits))
        if bad_n or bad_c:
            ans.status = "unverified"
            ans.notes.append("요약의 " + ("숫자 " + ", ".join(bad_n) if bad_n else "인용 번호 " + ", ".join(bad_c)) + "을(를) 근거에서 확인하지 못해 요약은 표시하지 않고 찾은 근거만 보여 드립니다.")
            ans.summary = ""
        else:
            ans.status = "ok"
        ans.ms = int((time.perf_counter() - t0) * 1000)
        return ans


def compose_text(ans: DocAnswer, query: str) -> str:
    """사용자에게 보일 문장. 출처 줄은 코드가 만든다."""
    if ans.status == "empty":
        return " ".join(ans.notes) or f"'{query}'에 관한 근거를 찾지 못했습니다."
    lines = [ans.summary] if ans.summary else [*ans.notes]
    lines.append("근거:")
    lines += [source_line(r) for r in ans.rows]
    return "\n".join(lines)


def source_line(r: dict[str, Any]) -> str:
    """근거 한 줄: 번호·출처·쪽·원문 주소(국가법령정보센터). 반복형 에이전트가 답 끝에 붙이는 법령도 같은 줄을 쓴다."""
    return f"[{r['n']}] {r['source']}" + (f" · 쪽 {r['pages']}" if r.get("pages") else "") + (f" · 원문 {r['url']}" if r.get("url") else "")


# ── 켜기(자동) ────────────────────────────────────────────────
_state: dict[str, Any] = {"d": None, "retry_at": 0.0}
_RETRY_SECONDS = 300


def _make() -> DocSearch:
    import boto3
    from botocore.config import Config

    # 검색은 보통 1초 안팎, 요약은 2~5초다. 오래 멈춘 호출을 일찍 끊고 한 번 다시 부른다(12-10: 30초 제한에서 검색 한 번이 61초)
    cfg, cfg_br = (Config(connect_timeout=3, read_timeout=s, tcp_keepalive=True, retries={"total_max_attempts": 2}) for s in (5, 12))
    kb = os.environ.get("RAG_KB_ID") or boto3.client("ssm", region_name=rq.REGION).get_parameter(Name=SSM_KB_ID)["Parameter"]["Value"]
    rt = boto3.client("bedrock-agent-runtime", region_name=rq.REGION, config=cfg)
    # 권한을 먼저 본다(Retrieve가 거부되면 예외 → 꺼진 채 '연결 전' 안내로 계속한다)
    rt.retrieve(knowledgeBaseId=kb, retrievalQuery={"text": "대기환경보전법"}, retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 1}})
    from app.local_bridge import bridge_from_env

    br = bridge_from_env() or boto3.client("bedrock-runtime", region_name=rq.REGION, config=cfg_br)  # 로컬 다리: 요약 모델 호출도 대신 답한다
    return DocSearch(rt, br, kb, os.environ.get("RAG_MODEL"))


def get_docsearch() -> DocSearch | None:
    """DOCS_SEARCH_ENABLED: 0 끔 · 1 강제 · 없음 자동(Retrieve가 되면 켬, 안 되면 5분 뒤 다시 시도)."""
    mode = os.environ.get("DOCS_SEARCH_ENABLED", "auto")
    if mode == "0":
        return None
    if _state["d"] is not None:
        return _state["d"]
    if mode != "1" and time.monotonic() < _state["retry_at"]:
        return None
    try:
        _state["d"] = _make()
    except Exception as e:  # noqa: BLE001 권한 없음·ID 없음·네트워크
        log.warning("docs search off (%s)", type(e).__name__)
        _state["retry_at"] = time.monotonic() + _RETRY_SECONDS
        return None
    return _state["d"]
