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

from app import rag_query as rq

log = logging.getLogger("agent")

SSM_KB_ID = "/tms/app/config/rag-knowledge-base-id"
CURRENT = ["현행"]  # 구판을 피한다
TOP = 5
FETCH = 10  # 문서를 지목하지 않은 질문은 10개를 받아 문서별로 골고루 5개를 쓴다(아래 diversify_hits)
POLLUTANT_KO = {"nox": "질소산화물", "sox": "황산화물", "dust": "먼지", "hcl": "염화수소", "hf": "불화수소", "nh3": "암모니아", "co": "일산화탄소"}
DIVERSIFY = os.environ.get("DOCS_DIVERSIFY", "0") == "1"  # 기본 꺼짐. 1이면 켠다. 요약 품질 비교(2026-11-27, 질문 10개)에서 정답 문서 포함은 늘었지만 요약이 더 좋아진다는 근거가 없어(3/10 악화) 켜지 않는다.
PER_DOC = int(os.environ.get("DOCS_DIVERSIFY_PER_DOC", "1"))  # 문서별로 앞에서 몇 개까지 먼저 쓰는지(1: 가장 고르게, 2: 덜 바꿈)
_NUMTOK = re.compile(r"\d+(?:[.,]\d+)*")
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


def bad_citations(summary: str, n_hits: int) -> list[str]:
    return [c for c in _CITE.findall(summary) if not 1 <= int(c) <= n_hits]


def diversify_hits(hits: list[rq.Hit], keep: int = TOP, per_doc: int = 1) -> list[rq.Hit]:
    """같은 문서의 조각이 상위를 독점하지 못하게, 문서별로 앞에서 per_doc개씩을 먼저 보여 주고 나머지는 뒤로 보낸 다음 keep개만 쓴다.

    시행규칙 별표처럼 조각이 아주 많은 문서가 상위를 채워 다른 문서(시행령·고시)의 근거가 밀려나는 문제를 줄인다.
    저장된 평가(scripts/kb_eval, 126개 질문·정답 문서 기준): 5위 안에 정답 문서가 들어간 비율 95% → 98%. 답의 품질을 직접 재지는 않았다.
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
        out.append({"n": h.rank, "source": h.cite(), "pages": h.pages, "excerpt": body[:160] + ("…" if len(body) > 160 else "")})
    return out


class DocSearch:
    """rt = bedrock-agent-runtime(Retrieve), br = bedrock-runtime(요약). 둘 다 밖에서 받는다(시험에서 가짜를 넣는다)."""

    def __init__(self, rt: Any, br: Any, kb_id: str, model: str | None = None, top: int = TOP) -> None:
        self.rt, self.br, self.kb_id, self.model, self.top = rt, br, kb_id, model, top

    def search(self, query: str, pollutant: str | None = None, question: str = "") -> DocAnswer:
        t0 = time.perf_counter()
        text = f"{query} {POLLUTANT_KO.get(pollutant or '', '')}".strip()
        targets = rq.find_targets(f"{question} {query}")  # "시행령 별표 8"처럼 문서를 지목했는지
        spread = not targets and DIVERSIFY  # 문서를 지목했으면 그 문서의 조각을 그대로 쓴다
        res = rq.retrieve(self.rt, self.kb_id, text, top=FETCH if spread else self.top, statuses=CURRENT, targets=targets)
        if spread:
            res.hits = diversify_hits(res.hits, keep=self.top, per_doc=PER_DOC)
        ans = DocAnswer("empty", n_hits=len(res.hits))
        if not res.hits:
            ans.notes.append("현행 법령·고시에서 관련 근거를 찾지 못했습니다.")
            ans.ms = int((time.perf_counter() - t0) * 1000)
            return ans
        # 요약 모델에는 사용자의 말을 주되, 후속 질문("그럼 먼지는?")이면 모델이 문맥을 풀어 쓴 검색어도 함께 준다
        res.question = f"{question} (검색어: {query})" if question and query not in question else (question or text)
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
        out = rq.answer(self.br, res, self.model)
        ans.summary, ans.model, ans.tokens_in, ans.tokens_out = out["text"].strip(), out["model"], out["tokens_in"], out["tokens_out"]
        bad_n, bad_c = unsupported_numbers(ans.summary, ans.context), bad_citations(ans.summary, len(res.hits))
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
    for r in ans.rows:
        lines.append(f"[{r['n']}] {r['source']}" + (f" · 쪽 {r['pages']}" if r["pages"] else ""))
    return "\n".join(lines)


# ── 켜기(자동) ────────────────────────────────────────────────
_state: dict[str, Any] = {"d": None, "retry_at": 0.0}
_RETRY_SECONDS = 300


def _make() -> DocSearch:
    import boto3
    from botocore.config import Config

    cfg = Config(connect_timeout=3, read_timeout=30, retries={"max_attempts": 1})
    kb = os.environ.get("RAG_KB_ID") or boto3.client("ssm", region_name=rq.REGION).get_parameter(Name=SSM_KB_ID)["Parameter"]["Value"]
    rt = boto3.client("bedrock-agent-runtime", region_name=rq.REGION, config=cfg)
    # 권한을 먼저 본다(Retrieve가 거부되면 예외 → 꺼진 채 '연결 전' 안내로 계속한다)
    rt.retrieve(knowledgeBaseId=kb, retrievalQuery={"text": "대기환경보전법"}, retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 1}})
    from app.local_bridge import bridge_from_env

    br = bridge_from_env() or boto3.client("bedrock-runtime", region_name=rq.REGION, config=cfg)  # 로컬 다리: 요약 모델 호출도 대신 답한다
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
