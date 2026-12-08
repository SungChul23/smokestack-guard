"""고정 계획과 Supervisor의 코드 분류(아는 말만 좁힌다. 모르면 모델 분류나 일반 Agent로 넘긴다: 정규식 관문 원칙).

- 고정 계획: 막연한 전체 상태('지금 괜찮아?') → 전국 초과·근접·미수신(모델 없이). 기록 변경 요청·탈옥은 이미 입력 가드(guard.py)가 막는다.
- 분야 말: 법령·의무·신고·기한('방법'의 '법'은 아니다) → law, 판정·단계·예측 → decision('경고 났을 때 해야 할 일'은 law만), 영상 → video, 초과·값·순위·추이·수신 → data. 여럿이면 여럿(최대 3).
- 분야 말이 없는 이어지는 질문('그럼 SOx는?')은 직전 턴의 분야.
"""

from __future__ import annotations

import re

WHOLE = re.compile(r"^\s*(지금|전체|다들?|오늘)?\s*(괜찮|이상\s*없|상황\s*어때|문제\s*없)[가-힣]{0,4}\s*[?？!.]*\s*$")  # 뒤에 대상이 붙으면 모델로(12-05)
W_LAW = re.compile(r"뭔지|뜻이|란\s*뭐|용어|정의|법령|법률|법적|법상|법에|시행령|시행규칙|고시|의무|신고|(?<!찾)기한|처분|위반|불이익|부착\s*대상|주기|정도\s*검사|(?<!름)(?:이|가)\s*뭐야|무슨\s*뜻|차이가\s*뭐|누가\s*(?:판단|정해|하)|부과금|기준이\s*(?:몇|얼마|어떻게)|받아야|고쳐야|며칠\s*안에|과태료|벌금|처벌|규정|해야\s*(해|하|돼|되|할)|해도\s*(돼|되)|언제까지|보관|선임|절차|조치|책임|어떻게\s*(해|하나|하지|해야|대응|처리)\s*[?？.]?\s*$")
W_DEC = re.compile(r"판정|주의\s*(단계|이상)|경고\s*(단계|뜬|야|인)|경고가\s*(?:왜|떴|났|예상)|위험|판단\s*보류|곧\s*넘|넘을|예측|확률|AI")
W_VID = re.compile(r"영상|카메라|CCTV|사진")
W_DATA = re.compile(r"초과|농도|값|수치|순위|추이|수신|안\s*들어|평균|최고|최대|최소|여유|높은|낮은|ppm|비교|상태|요약|정보|어때|몇\s*곳|목록|번\s*굴뚝|굴뚝들|1등|1위|\d+위"
                    r"|가동\s*중지|그래프|넘었|가까운|근접|합계|총합|(?:번째|처음|마지막)(?:으로|로)?\s*본|자료|언제부터|패턴|시간대|기준\s*(?:대비|까지)|남았|퍼센트|\d+\s*%|넘[은긴는었]\s*(?:곳|굴뚝|데)|근접|찾아|어디\s*있|주소|상위|제일\s*높|가장\s*높|높았던|\d+\s*곳|끊[기긴김겼]|공백|결측|null|리스트|모든\s*(?:굴뚝|사업장)|즐겨\s*찾기|내\s*사업장|관심\s*사업장|급등|급증|갑자기\s*(?:오른|올라|높아|튄|뛴)|치솟|굴뚝\s*(?:다|전부|전체)|몇\s*개|현황|사업장\s*별|시군구|지역\s*별|성적표|밤사이", re.I)  # 상태·목록 말(2026-12-05)
# 법령 말이 데이터 질문 속에 쓰인 꼴(12-06 리뷰: '오늘 상태가 뭐야'·'1위가 뭐야'가 법령+데이터, '이번달 위반 굴뚝'이 법령만).
# 이 꼴만 걸렸고 데이터 말이 함께 있으면 법령으로 보내지 않는다. 데이터 말이 없으면('위반하면 어떻게 돼?') 그대로 법령.
_RESULT_ASK = r"(?:상태|\d+\s*위|1등|값|수치|순위|결과|최고|최대|최소|평균|요약|현황|목록|추이)\s*(?:이|가)\s*뭐야"  # 결과를 묻는 '~가 뭐야'(용어 '표준산소농도가 뭐야'는 아니다)
_VIOLATING_RX = r"위반\s*(?:한|했던|된)?\s*(?:굴뚝|사업장|곳)"  # '위반 굴뚝' = 기준을 넘은 굴뚝(데이터). '법 위반이야?'는 법령
_LAW_WEAK = re.compile(_RESULT_ASK + "|" + _VIOLATING_RX + "|주기")
_VIOLATING = re.compile(_VIOLATING_RX)
_DATA_STRONG = re.compile(r"초과|수신|순위|추이|평균|값")
# 규정을 묻는 말투(12-06 측정: '30분 평균이 몇 번 넘어야 초과로 쳐?'가 데이터 말 때문에 데이터로만 갔다).
# 분야를 정하지 않고 모델 분류로 넘긴다(데이터 말과 함께 있고 법령 말이 없을 때만: 확실하지 않으면 모델로)
_RULE_ASK = re.compile(r"(?:으로|로)\s*(?:쳐|치[나니는]|쳐[요줘]|인정|간주|본다|보나|봐\s*[?？])|몇\s*번\s*(?:넘|이상|초과)[가-힣]*\s*(?:야|돼|되|하)|인정\s*(?:돼|되|받)|해당\s*(?:돼|되나|하나)|기준이\s*뭐|어떻게\s*(?:정해|계산|판단|세)")
# 이어 묻는 말: 지시어로 시작 · '…는?' · 'N번은' · 조건만 바꾸기('SOx로 바꿔'·'어제로'·'합계로'·'지금'·'밤사이', 12-04 반례 점검)
FOLLOW = re.compile(
    r"^\s*(그럼|그러면|그건|그거|그게|그중|그\s*중|이\s*중|거기서|여기서|거기|저기|이건|이거|이게|아니|또|다음|그리고|방금|아까|다시|그\s|이\s|저\s)"
    r"|빼고|만\s*(?:보여|알려|남겨)?\s*(?:줘|주세요)?\s*[.?？!]?\s*$"
    r"|[은는도]\s*요?\s*[?？]?\s*$|(번|호)\s*[은는도]?\s*[?？]?\s*$"
    r"|(으로|로)\s*(바꿔|바꾸|변경|다시|해|봐|보여|줘|ㄱ)|(으로|로)\s*[.?？!]?\s*$|말고"
    r"|^\s*(nox|sox|no2|so2|co|hcl|hf|nh3|tsp|먼지|질소|황산)"
    r"|^\s*(어제|오늘|지금|지난|이번|최근|그제|그저께|모레|내일|밤사이|주말|오전|오후|\d+\s*(시간|일|주))",
    re.I,
)
# 직전 답의 기준(기간·시각)을 묻는 말(12-07 운영: '몇시간 기준이야?'가 '이해하지 못했습니다'). 데이터 말(초과·순위 등)이 함께면 데이터 질문이다
_BASIS_ASK = re.compile(r"(?:몇\s*(?:시간|일|분|시)|언제|어느\s*(?:시점|시각|기간|시간)|무슨\s*기간|어떤\s*기간)\s*(?:기준|치|짜리)"
                        r"|기준\s*(?:시각|시간|기간|시점)\s*(?:이|은|가)?\s*(?:뭐|언제|어떻게|몇)|기간\s*(?:이|은)\s*(?:뭐|어떻게|언제|몇)")


# 넓힌 말투(12-07): '뭔·무슨·어떤 기준', '기준이 뭐야', '언제·몇 시 자료', '최신이야?'. 직전 답이 데이터 답일 때만 쓰인다(chat이 정한다).
# '배출허용기준이 뭐야'·'초과 기준이 뭐야'는 법령·정의 질문이라 법령 말이나 데이터 말이 있으면 빼고, 계산 방식('몇 개로 낸 거야')만 데이터 말이 있어도 된다
_BASIS_ASK2 = re.compile(r"(?:기준|자료|데이터)\s*(?:이|은|가|는)?\s*(?:뭐|뭔|무슨|어떤|어느|언제|몇\s*시)|(?:뭔|무슨|어떤|어느)\s*(?:기준|자료|데이터)"
                         r"|(?:언제|몇\s*시)\s*(?:자료|데이터)|최신(?:이야|인가|맞아|이에요|이지|인지)")
_CALC_ASK = re.compile(r"(?:몇\s*(?:개|건|칸)\s*으?로|어떻게)\s*(?:계산|낸|구한|셌|뽑)")
_LAW_NOUN = re.compile(r"허용|배출\s*기준|법|규정|과태료|위반|의무|시행|처분")


# 직전 답에 대한 반박('틀렸잖아·아닌데·잘못 나왔어', 12-08 결정): 모델 없이 직전 답의 기준을 다시 보이고 어디가 다른지 묻는다
_DISPUTE = re.compile(r"틀렸|틀린\s*(?:거|것|듯|데|게)|틀리잖|아닌데|아니잖|잘못\s*(?:됐|된|나왔|나온|나오|말|알려|본|봤)|이상한데|말이\s*안\s*(?:돼|되)|사실이\s*아니")


def dispute_ask(question: str) -> bool:
    q = question.strip()
    return len(q) <= 40 and bool(_DISPUTE.search(q)) and not _LAW_NOUN.search(q)


def basis_ask(question: str) -> bool:
    q = question.strip()
    if len(q) > 40 or _LAW_NOUN.search(q):
        return False
    if _CALC_ASK.search(q):
        return True
    return bool(_BASIS_ASK.search(q) or _BASIS_ASK2.search(q)) and not _DATA_STRONG.search(q)


_PRED_VALUE = re.compile(r"(예측|예상|예보)\s*(값|치|수치)")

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
REPORT_VAGUE = re.compile(r"^\s*(?:운영\s*)?(?:요약\s*)?(?:리포트|보고서)\s*(?:좀|를|을)?\s*(?:요약\s*)?(?:해\s*줘|해\s*주세요|보여\s*줘|만들어\s*줘|뽑아\s*줘|줘|주세요)?\s*[.?？!]*\s*$")
_REPORT_KIND = {"어제": "daily", "오늘": "today", "이번주": "weekly", "주간": "weekly", "지난7일": "weekly", "이번달": "monthly", "월간": "monthly", "지난달": "last_month"}


# '○○ 굴뚝 N … 왜 (지금) 초과·높게·경고…'(12-07 결정): 판단 근거를 모델 없이(queries_why). 굴뚝 번호가 있어야 한다
WHY_ASK = re.compile(r"^(?P<name>.+?)\s*(?P<poll>nox|sox|질소\s*산화물|황\s*산화물)?\s*(?:는|은|이|가)?\s*왜\s*(?:지금\s*)?(?:초과|높|넘|근접)", re.I)
_HAS_STACK = re.compile(r"굴뚝\s*\d|\d{1,3}(?:-\d{1,2})?\s*번")


def fixed_plan(question: str) -> list[dict] | None:
    m = WHY_ASK.search(question.strip())
    if m and _HAS_STACK.search(m.group("name")):
        poll = (m.group("poll") or "").lower().replace(" ", "")
        return [{"tool": "why_now", "args": {"scope": "stack_named", "name": m.group("name").strip(), "pollutant": "sox" if poll in ("sox", "황산화물") else "nox"}}]
    if WHOLE.search(question) or TROUBLE.search(question):
        return [dict(c, args=dict(c["args"])) for c in WHOLE_PLAN]
    m = REPORT_ASK.search(question)
    if m and re.search(r"보고|리포트", question) and (m.group("when") or re.search(r"운영|요약", question)):  # '보고서'만은 막연해 모델에게
        kind = _REPORT_KIND.get(re.sub(r"\s", "", m.group("when") or ""), "daily")
        return [{"tool": "report", "args": {"scope": "national", "kind": kind}}]
    if REPORT_VAGUE.search(question):  # 기간·범위 말 없는 '리포트 요약해줘'(12-07 운영): 종류·범위를 고르는 폼(모델 없이)
        return [{"tool": "request_form", "args": {"card": "report", "missing": []}}]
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
        if len(site) > 20 or any(rx.search(q) for rx in (W_DATA, W_LAW, W_DEC, W_VID)):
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
    """(분야 목록, 방식). 방식: code(분야 말) · follow(이어지는 질문) · ''(모름 → 모델 분류)."""
    q = _PRED_VALUE.sub("예측", question)  # '예측값·예상값'의 '값'은 측정값이 아니다(12-04 운영: 판정+데이터로 나뉨)
    d = [n for n, rx in (("video", W_VID), ("law", W_LAW), ("decision", W_DEC), ("data", W_DATA)) if rx.search(q)]
    if _VIOLATING.search(q) and "data" not in d:
        d.append("data")
    if "law" in d and "data" in d and not W_LAW.search(_LAW_WEAK.sub(" ", q)):
        d.remove("law")  # 법령 말이 약한 것뿐이고 데이터 말이 있다: 데이터 질문
    if "decision" in d and "data" in d and not _DATA_STRONG.search(q):
        d.remove("data")  # '굴뚝 판정 상태'처럼 데이터 말이 일반어(상태·정보)뿐이면 판정만
    if "data" in d and "law" not in d and _RULE_ASK.search(q):
        return [], ""  # 측정값 말 + 규정을 묻는 말투: 코드가 정하지 않는다(모델 분류)
    if d:
        return d[:3], "code"
    if prev_domain in ("data", "decision", "law") and FOLLOW.search(question):  # 이어 묻는 말일 때만(12-04 운영: 법령 답 뒤 'select'·'굴뚝 삭제'까지 법령으로)
        return [prev_domain], "follow"
    return [], ""
