"""고정 계획과 영상 말 분류. 분야(데이터·판정·법령)는 낱말로 정하지 않고 Supervisor 모델이 '답이 어디서 나오나'로 정한다(12-08).

- 고정 계획: 막연한 전체 상태('지금 괜찮아?')·문제 있는 곳 → 전국 초과·근접·미수신, '어제 운영 요약 보고' → 리포트, 이름만 입력 → 요약(모델 없이).
- 영상 말 → video(영상 결과는 K-TMS 굴뚝과 섞지 않는 격리 원칙이라 코드가 따로 받는다).
- 12-08 정리: 분야 낱말(W_LAW·W_DEC·W_DATA와 보정 정규식)·이어 묻기(FOLLOW)·'몇 시간 기준이야' 빠른 길(basis_ask)을 지웠다.
  법령 질문이 '초과' 같은 데이터 말 때문에 데이터로 새던 원인이었다. 이어 묻기는 Supervisor가 [직전]을 보고, 기준 질문은 last_basis 도구가 맡는다.
"""

from __future__ import annotations

import re

WHOLE = re.compile(r"^\s*(지금|전체|다들?|오늘)?\s*(괜찮|이상\s*없|상황\s*어때|문제\s*없)[가-힣]{0,4}\s*[?？!.]*\s*$")  # 뒤에 대상이 붙으면 모델로(12-05)
W_VID = re.compile(r"영상|카메라|CCTV|사진")

WHOLE_PLAN = [
    {"tool": "attention", "args": {"condition": "exceed", "period": "latest"}},
    {"tool": "attention", "args": {"condition": "near", "period": "latest"}},
    {"tool": "reception", "args": {"view": "missing", "period": "latest"}},
]


# 막연한 '문제 있는 굴뚝'(12-07 운영: '문제있는 굴뚝은?'에 폼) — 전체 상태와 같은 고정 계획
TROUBLE = re.compile(r"^\s*(?:지금|오늘|전국|혹시)?\s*(?:문제\s*(?:있는|된|인|생긴)|이상\s*(?:한|있는)|위험한)\s*(?:굴뚝|곳|사업장)(?:들)?\s*(?:은|이|는)?\s*"
                     r"(?:있어|있나|있니|있어요|어디|어디야|뭐야|알려\s*줘|보여\s*줘)?\s*[?？!.]*\s*$")


# 운영 요약 보고(12-07 재시험: 화면 입력칸 예시 '어제 운영 요약 보고'가 사과로 끝남. report는 모델 도구 목록에 없다)
REPORT_ASK = re.compile(r"^\s*(?P<when>어제|오늘|이번\s*주|주간|지난\s*7일|이번\s*달|월간|지난\s*달|지난달)?\s*(?:의\s*)?(?:운영\s*)?(?:요약\s*)?(?:보고서?|리포트)"
                        r"\s*(?:좀|를|을)?\s*(?:보여\s*줘|만들어\s*줘|줘|주세요|알려\s*줘)?\s*[.?？!]*\s*$")
_REPORT_KIND = {"어제": "daily", "오늘": "today", "이번주": "weekly", "주간": "weekly", "지난7일": "weekly", "이번달": "monthly", "월간": "monthly", "지난달": "last_month"}


def fixed_plan(question: str) -> list[dict] | None:
    if WHOLE.search(question) or TROUBLE.search(question):
        return [dict(c, args=dict(c["args"])) for c in WHOLE_PLAN]
    m = REPORT_ASK.search(question)
    if m and re.search(r"보고|리포트", question) and (m.group("when") or re.search(r"운영|요약", question)):  # '보고서'만은 막연해 모델에게
        kind = _REPORT_KIND.get(re.sub(r"\s", "", m.group("when") or ""), "daily")
        return [{"tool": "report", "args": {"scope": "national", "kind": kind}}]
    return None


_NAME_STACK = re.compile(r"^(.+?)\s*(?:굴뚝\s*\d{1,3}(?:-\d{1,2})?|\d{1,3}(?:-\d{1,2})?\s*(?:번|호기?)\s*(?:굴뚝)?)$")


def name_only_plan(question: str, db: object) -> list[dict] | None:
    """입력 전체가 사업장 이름 하나(또는 '사업장 + 굴뚝 번호')면 모델 없이: 굴뚝은 한 장 요약, 사업장은 사업장 요약(12-07 결정).
    화면이 고른 대상의 이름을 입력칸에 미리 써 주므로(12-04) 그대로 보내면 이름만 온다. 12-07 운영: '대한유화㈜ 온산공장 굴뚝 65'에 모델이 대상 모름 폼.
    이름이 사업장 목록의 한 곳과 정확히 같으면 그곳. 이름 앞부분이 여러 곳에 맞으면('포스코', 12-07 운영: '범위 밖' 안내) 같은 도구로 불러
    사업장 후보(needs_input)를 고르게 한다. 다른 말(분야 말)이 붙으면 모델이 정한다."""
    from app.site_names import variants
    from app.tools.core import NORM_SQL, norm_name, region_cond

    q = question.strip()
    if not q or len(q) > 60 or db is None:
        return None
    m = _NAME_STACK.match(q)
    site = (m.group(1) if m else q).strip()
    if not norm_name(site):
        return None
    hits = db.query(f"SELECT site_id FROM ref.site WHERE {NORM_SQL.format(col='display_name')} = %s LIMIT 2", [norm_name(site)])
    if len(hits) != 1:
        if len(site) > 20 or W_VID.search(q):  # 다른 말이 붙으면 아래 이름 앞부분 대조에서 걸러진다
            return None
        where, args = region_cond(site)
        if db.query(f"SELECT 1 FROM ref.site si WHERE {where} LIMIT 1", args):  # '울산'·'천안'은 지역 이름: 모델이 정한다
            return None
        # 입력 전체가 사업장 이름의 앞부분('포스코')이거나, 가운데여도 10곳 이하('하이닉스')일 때만 이름으로 본다.
        # 조각 찾기(오타·말 떼기)는 쓰지 않는다: '가나 굴뚝 보여줘'까지 이름으로 봤다. '화학'(35곳)처럼 흔한 낱말은 모델에게
        expr = NORM_SQL.format(col="si.display_name")
        pre = sub = 0
        for v in variants(site):
            n = norm_name(v)
            if not n:
                continue
            c = db.query(f"SELECT count(*) FILTER (WHERE {expr} LIKE %s) AS pre, count(*) FILTER (WHERE {expr} LIKE %s) AS sub FROM ref.site si", [n + "%", "%" + n + "%"])[0]
            pre, sub = max(pre, c["pre"]), max(sub, c["sub"])
        if not (pre or 1 <= sub <= 10):
            return None
    if m:
        return [{"tool": "stack_summary", "args": {"scope": "stack_named", "name": q}}]
    return [{"tool": "site_view", "args": {"scope": "site_named", "name": q}}]


def code_route(question: str, prev_domain: str | None) -> tuple[list[str], str]:
    """(분야 목록, 방식). 영상 말만 코드가 정한다(code). 나머지는 빈 목록 → Supervisor 모델 분류."""
    return (["video"], "code") if W_VID.search(question) else ([], "")
