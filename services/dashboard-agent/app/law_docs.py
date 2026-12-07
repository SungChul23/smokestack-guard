"""법령 문서 목록(지식 기반에 든 문서, 2026-12-06): 법령 Agent가 질문에 답할 문서를 고르고, 출처마다 원문 링크를 단다.

원본은 services/rag-docs/docs_catalog.csv(A 담당). 서버 이미지에는 app/만 들어가므로 필요한 칸만 law_docs.json에 옮겨 둔다.
원본이 바뀌면 다시 만든다(tests/test_prod_1204.py의 대조 시험이 어긋나면 실패한다).
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from urllib.parse import quote

# 제목만으로는 무엇을 정하는지 모르는 본문에 붙이는 설명(모델이 문서를 고를 때 본다)
NOTES = {
    "air-act": " (개선명령·조업정지·허가취소·초과부과금·벌칙 조항)",
    "air-decree": " (개선명령 기간·부과금 산정 절차 조항)",
    "air-rule": " (측정기기 운영·자가측정·기록 의무 조항)",
}


@cache
def docs() -> list[dict[str, str]]:
    return json.loads((Path(__file__).with_name("law_docs.json")).read_text(encoding="utf-8"))


def ids() -> list[str]:
    return [d["doc_id"] for d in docs()]


def catalog_text() -> str:
    """법령 Agent 규칙 끝에 붙는 [문서 목록](캐시되는 앞부분)."""
    return "\n".join(f"{d['doc_id']}: {d['law_name']} {d['title_ko']}{NOTES.get(d['doc_id'], '')}" + ("" if d["effective_status"] == "현행" else " (구판)") for d in docs())


def link(doc_id: str | None) -> str:
    """국가법령정보센터 원문(법령 단위). 법률·시행령·시행규칙은 '법령', 고시·규정은 '행정규칙'. 모르면 빈 글."""
    d = next((x for x in docs() if x["doc_id"] == doc_id), None)
    if not d or not d.get("law_name") or "편람" in d["law_name"]:
        return ""
    kind = "법령" if d.get("authority_class") in ("법률", "시행령", "시행규칙") else "행정규칙"
    return f"https://www.law.go.kr/{kind}/{quote(d['law_name'].replace(' ', ''))}"
