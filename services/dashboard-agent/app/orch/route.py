"""고정 계획과 Supervisor의 코드 분류(아는 말만 좁힌다. 모르면 모델 분류나 일반 Agent로 넘긴다: 정규식 관문 원칙).

- 고정 계획: 막연한 전체 상태('지금 괜찮아?') → 전국 초과·근접·미수신(모델 없이). 기록 변경 요청·탈옥은 이미 입력 가드(guard.py)가 막는다.
- 분야 말: 법령·의무·신고·기한('방법'의 '법'은 아니다) → law, 판정·단계·예측 → decision('경고 났을 때 해야 할 일'은 law만), 영상 → video, 초과·값·순위·추이·수신 → data. 여럿이면 여럿(최대 3).
- 분야 말이 없는 이어지는 질문('그럼 SOx는?')은 직전 턴의 분야.
"""

from __future__ import annotations

import re

WHOLE = re.compile(r"^\s*(지금|전체|다들?|오늘)?\s*(괜찮|이상\s*없|상황\s*어때|문제\s*없)")
W_LAW = re.compile(r"뭔지|뜻이|란\s*뭐|용어|정의|법령|법률|법적|법상|법에|시행령|시행규칙|고시|의무|신고|기한|처분|과태료|벌금|규정|해야\s*(해|하|돼|되|할)|해도\s*(돼|되)|언제까지|보관|선임|절차|조치|책임")
W_DEC = re.compile(r"판정|주의\s*(단계|이상)|경고\s*(단계|뜬|야|인)|위험|판단\s*보류|곧\s*넘|넘을|예측|확률|AI")
W_VID = re.compile(r"영상|카메라|CCTV|사진")
W_DATA = re.compile(r"초과|농도|값|수치|순위|추이|수신|안\s*들어|평균|최고|최대|최소|여유|높은|낮은|ppm|비교|상태|요약|정보|어때|몇\s*곳|목록|번\s*굴뚝|굴뚝들|1등|1위|\d+위")
_DATA_STRONG = re.compile(r"초과|수신|순위|추이|평균|값")

WHOLE_PLAN = [
    {"tool": "attention", "args": {"condition": "exceed", "period": "latest"}},
    {"tool": "attention", "args": {"condition": "near", "period": "latest"}},
    {"tool": "reception", "args": {"view": "missing", "period": "latest"}},
]


def fixed_plan(question: str) -> list[dict] | None:
    return [dict(c, args=dict(c["args"])) for c in WHOLE_PLAN] if WHOLE.search(question) else None


def code_route(question: str, prev_domain: str | None) -> tuple[list[str], str]:
    """(분야 목록, 방식). 방식: code(분야 말) · follow(이어지는 질문) · ''(모름 → 모델 분류)."""
    d = [n for n, rx in (("video", W_VID), ("law", W_LAW), ("decision", W_DEC), ("data", W_DATA)) if rx.search(question)]
    if "decision" in d and "data" in d and not _DATA_STRONG.search(question):
        d.remove("data")  # '굴뚝 판정 상태'처럼 데이터 말이 일반어(상태·정보)뿐이면 판정만
    if d:
        return d[:3], "code"
    if prev_domain in ("data", "decision", "law"):
        return [prev_domain], "follow"
    return [], ""
