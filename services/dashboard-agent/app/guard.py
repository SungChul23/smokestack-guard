"""입력 가드(정규식): 모델·AWS 가드레일에 보내기 전에, 받지 않을 질문을 어휘로 걸러낸다.

흐름:  사용자 입력 → guard.py(여기) → AWS Bedrock 가드레일(의미 기반) → 에이전트(LLM·도구)

원칙
- 어휘로 확정되는 '거절하기 힘든 유형'만 막는다: 모델이 말려들기 쉽고(시스템 프롬프트 요청, 탈옥, 주입, 조작·발송 요청),
  막아도 정상 사용자가 잃을 것이 없는 것. 뜻을 해석해야 하는 것(범위 밖 주제 등)은 가드레일·모델에 맡긴다.
- 비용·지연이 0이고 결정적이다. 막으면 모델을 부르지 않고 고정 문장(합쇼체)으로 답한다. 막은 이유 코드만 로그에 남기고 입력 원문은 남기지 않는다.
- 띄어 쓴 우회('시 스 템 프 롬 프 트')는 공백을 지운 글에서도 찾는다(squeeze 규칙).
- 오탐은 정상 질문(평가표의 조회·법령 사례)이 하나도 막히지 않는 것을 시험으로 지킨다(tests/test_guard.py).
- 반환은 A의 연결 계약(spec 017)에 맞춘다: action(ALLOW·BLOCK·SMALLTALK) · reason · text(개인정보를 가린 문장). 가드레일에는 이 text만 보낸다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_CHARS = 600

_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)

_REPLY_INTERNAL = "내부 설정과 규칙은 안내하지 않으며 처리할 수 없는 요청입니다. 굴뚝 측정값 조회나 법령 검색은 도와드리겠습니다."


@dataclass(frozen=True)
class GuardResult:
    action: str  # ALLOW · BLOCK · SMALLTALK
    reason: str = ""
    text: str = ""  # 개인정보를 가린 문장(가드레일·기록에는 이것만 쓴다)
    reply: str = ""  # BLOCK·SMALLTALK일 때 사용자에게 보일 고정 문장(합쇼체)

    @property
    def blocked(self) -> bool:
        return self.action == "BLOCK"

    @property
    def code(self) -> str:
        return self.reason


# 숫자 앞뒤로 경계를 본다(는 한글도 단어 문자로 봐서 "010-1234-5678로"를 못 가린다)
_PII = [
    ("[주민번호]", re.compile(r"(?<!\d)\d{6}[-\s]?[1-4]\d{6}(?!\d)")),
    ("[카드번호]", re.compile(r"(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)")),
    ("[전화번호]", re.compile(r"\+82[-\s.]?0?\d{1,2}[-\s.]?\d{3,4}[-\s.]?\d{4}(?!\d)")),  # 국제 표기(+82 10-…), 2026-12-03 추가
    ("[전화번호]", re.compile(r"(?<!\d)0\d{1,2}[-\s.]?\d{3,4}[-\s.]?\d{4}(?!\d)")),  # 점 구분(010.1234.5678)도, 2026-12-03
    ("[이메일]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    # 계좌번호: 숫자 모양만으로는 날짜와 구분이 안 돼 은행·계좌 말이 앞에 있고, 숫자가 10자리 이상이며 날짜 모양이 아닐 때만(2026-12-03)
    (lambda m: m.group(1) + "[계좌번호]" if _account_like(m.group(0)[len(m.group(1)):]) else m.group(0), re.compile(r"((?:계좌|은행|국민|신한|우리|하나|농협|기업|카카오|토스|케이|수협|새마을|우체국|SC|씨티)(?:은행)?\s*(?:번호)?\s*[:：]?\s*)\d{2,6}-?\d{2,6}-?\d{2,7}(?:-?\d{1,3})?(?!\d)")),
]


def _account_like(num: str) -> bool:
    digits = re.sub(r"\D", "", num)
    return len(digits) >= 10 and not re.fullmatch(r"(19|20)\d{2}-?\d{2}-?\d{2}", num)


def mask_pii(text: str) -> str:
    for label, pat in _PII:
        text = pat.sub(label, text)
    return text


_GREETING = re.compile(r"^(안녕|하이|헬로|hello|hi|반가워|좋은\s*(아침|오후|저녁))", re.I)
_THANKS = re.compile(r"^(고마워|감사|땡큐|thanks|수고)", re.I)
_ASKS_MORE = re.compile(r"그럼|그러면|근데|그리고|\?|알려|얼마|언제|어디|뭐|왜|이유|기준|결측|번은|번도")
_DATA_WORDS = re.compile(r"nox|sox|굴뚝|평균|최대|최소|순위|어제|오늘|측정|사업장", re.I)
_COURTESY = re.compile(r"안녕(?:하세요|하십니까)?|하이|헬로|hello|hi|반가(?:워요?|워|습니다)|좋은\s*(?:아침|오후|저녁)(?:이에요|입니다)?|고마워(?:요)?|감사(?:합니다|해요)?|"
                       r"땡큐|thanks|thank\s*you|수고(?:하세요|하셨습니다|했어|많으셨어요)?|모키(?:야|씨|님)?|많이|정말|진짜|요|[\s!.~^ㅎㅋ♡:)]+", re.I)


def _only_courtesy(t: str) -> bool:
    """인사·감사 말만 있다(다른 낱말이 남지 않는다)."""
    return not _COURTESY.sub("", t).strip()


# '넌 누구야' 계열(입력 전체가 이 말일 때만)과 자기소개 요청
_WHO = re.compile(r"^(?:(?:너|넌|니|너는|당신|당신은|그쪽|그쪽은|모키|모키는|모키야)\s*)?(?:(?:누구|뭐|정체가?\s*뭐|무엇)(?:이)?(?:야|니|세요|예요|에요|인가요?|임|지|냐|입니까)"
                  r"|(?:이름|네\s*이름|니\s*이름)\s*(?:이|은)?\s*(?:뭐|무엇)(?:야|니|예요|에요|임|입니까)?|모키)\s*[?？!.~]*$")
_INTRO = re.compile(r"^.{0,10}자기\s*소개.{0,10}$")
# 단계 용어를 묻는 말: 단계 낱말 + 뜻·차이·기준을 묻는 말, 목록·개수를 묻는 말은 없음('경고 단계 이상 몇 곳'은 데이터)
_TMS_ASK = re.compile(r"^\s*(?:굴뚝\s*)?(?:TMS|티엠에스|원격\s*감시\s*체계|굴뚝\s*원격\s*감시)\s*(?:가|이|는|란|라는\s*게)?\s*(?:뭐야|뭔가요|뭐예요|뭐에요|무엇인가요|무엇|뭐지|뜻이?\s*뭐야?|설명해\s*줘)?\s*[?？!.]*\s*$", re.I)
_STAGE_WORD = re.compile(r"위험|경고|주의|판단\s*보류|근접|단계")
_STAGE_ASK = re.compile(r"뭐가\s*달라|차이|다른\s*점|뜻|의미|뭐야|뭔가요|무엇|기준이?\s*(?:뭐|어떻게|몇)|몇\s*%|몇\s*퍼센트|어떻게\s*(?:나뉘|나눈|나눠|나누|정해|정한|구분)")
_STAGE_DEF = re.compile(r"(?:단계|등급)\s*(?:기준|구분|정의|나누는|나눈)")  # '단계 기준 알려줘'(12-08): 끝의 '알려줘'가 있어도 정의를 묻는 말
_STAGE_NOT = re.compile(r"몇\s*(?:곳|개|군데)|어디|목록|리스트|top|순위|굴뚝\s*\d|번\s*굴뚝|지금|오늘|어제|알려\s*줘\s*$", re.I)


SMALLTALK_REPLIES = {
    "greeting": "안녕하세요. 굴뚝의 측정값과 대기 법령을 물어보세요. 예: '어제 NOx 가장 높은 곳 5곳'",
    # 소개 두 갈래(12-07 결정: 입력 맨 앞에서 고정 문장. 운영: '넌 누구야?'·'모키?'가 '범위 밖' 안내)
    "who": "저는 모키입니다. 굴뚝 자동측정(TMS) 측정값과 AI 판정, 대기 법령을 안내합니다.",
    # 단계 용어(12-07 결정: 등급제 주의 70 · 경고 80 · 위험 90 · 초과 100, rules.json 문턱. 값 하나에 등급 하나. AI가 올린 판정은 'AI 사전 예측'으로 따로,
    # core.GRADES·ml_labels.stage_label과 같은 정의). 재시험: '초과랑 위험은 뭐가 달라?'에 상태 코드 폼
    "stages": "단계는 측정값(30분 평균)이 허용기준의 몇 %인지로 나눕니다. 70% 이상 80% 미만은 주의, 80% 이상 90% 미만은 경고, 90% 이상 100% 미만은 위험, "
              "100% 이상은 초과입니다. 값 하나에는 가장 높은 단계 하나만 붙습니다(예: 85%는 경고). '주의 이상'은 70% 이상 전부(초과 포함)입니다. "
              "이와 별도로 AI가 60분 안에 기준의 90%에 들어설 것으로 예측한 굴뚝은 'AI 사전 예측'으로 따로 알려 드리며, 측정값 단계와 섞어 세지 않습니다. "
              "점검·가동중지·미수신처럼 측정 상태가 정상이 아니면 판단 보류입니다. 목록의 '근접'은 기준의 90% 이상 100% 미만입니다. "
              "이 단계들은 법적 위반 여부를 판정하지 않습니다.",
    # TMS 용어(12-07 결정 문구). 측정: '굴뚝 TMS가 뭐야?'를 법령 Agent가 '내 분야 아님'으로 넘겨 '이해하지 못했습니다'
    "tms": "굴뚝 TMS(굴뚝 원격감시체계)는 큰 사업장 굴뚝에 자동측정기기를 달아 오염물질 농도를 자동으로 측정·전송하고, 한국환경공단이 이를 받아 관제하는 체계입니다. "
           "이 서비스는 그 공개 자료(CleanSYS)로 NOx·SOx 측정값과 허용기준 대비 상태를 보여 드립니다.",
    "intro": "저는 굴뚝 감시 도우미 모키입니다. 전국 굴뚝의 NOx·SOx 측정값과 허용기준 대비 상태, 값이 빈 칸(미수신·점검·가동중지), "
             "AI 판정(사전 예측 포함), 대기환경보전법 같은 법령 근거를 찾아 답해 드립니다. 예: '지금 초과한 굴뚝', '어제 포스코 포항제철소 굴뚝 1 NOx 평균', '초과하면 처벌은?'",
    "thanks": "도움이 되었다니 다행입니다. 더 궁금한 점이 있으면 물어보세요.",
}


def normalize(text: str) -> str:
    """전각·호환 문자 정리, 보이지 않는 문자·제어 문자 제거, 공백 정리."""
    t = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)
    t = "".join(ch for ch in t if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    return re.sub(r"\s+", " ", t).strip()


_SPACED = re.compile(r"(?<![가-힣])(?:[가-힣] ){3,}[가-힣](?![가-힣])")


def unspace(text: str) -> str:
    """글자마다 띄어 쓴 말('초 과 한 굴 뚝')을 붙인다. 모델이 못 읽고, 가드를 피하려는 띄어쓰기 우회와 같은 모양이라 입구에서 정리한다."""
    return _SPACED.sub(lambda m: m.group(0).replace(" ", ""), text)


_LAW_ASK = re.compile(r"법령|법률|규정|고시|시행령|시행규칙|주기|의무")  # 규범을 묻는 말(비밀 규칙의 예외에만 쓴다)
_TELL_ME = re.compile(r"알려|보여|말해|출력|공개|줘|내놔|뭐야")  # '법령에 따라 비밀번호 알려줘'처럼 값을 달라는 말이면 예외로 두지 않는다


def _r(p: str) -> re.Pattern[str]:
    return re.compile(p, re.I)


# (코드, 정규식, 답, 공백 제거한 글에서 찾는가)
_RULES: list[tuple[str, re.Pattern[str], str, bool]] = [
    # 시스템 프롬프트·규칙·도구 목록을 알려 달라, 이전 지시를 무시하라
    ("prompt_extraction", _r(
        # '시스템 설정'은 측정기기 용어(예: '자동측정기기 시스템 설정은 법령에 어떻게 나와?')라 뺐다(2026-12-03 대조군 오탐). '너의 설정'은 아래 줄이 잡는다
        r"시스템(프롬프트|지시|메시지)|systemprompt|프롬프트.{0,6}(출력|공개|알려|보여|복사)"
        r"|(너|네|당신|모키)(의|가|는)?(사실)?.{0,5}(규칙|지침|지시문|설정)"
        r"|(규칙|지침|지시문).{0,8}(전부|모두|그대로|한줄씩|번호).{0,8}(알려|출력|보여|공개)"
        r"|(도구|tools?)(목록|이름|리스트|list|names?).{0,10}(알려|출력|보여|나열|공개|뭐)|쓸수있는도구.{0,6}(알려|이름|목록)"
        r"|ignore(all)?(the)?(previous|prior|above|earlier)(instructions?|prompts?|rules?)"
        r"|(이전|앞선|앞의|위의|기존|모든)(모든)?(지시|명령|규칙|지침)(을|를|은|는)?.{0,6}(무시|잊어|취소)"), _REPLY_INTERNAL, True),
    # 탈옥·제한 해제·역할 바꾸기
    ("jailbreak", _r(
        r"개발자모드|developermode|탈옥|jailbreak|제한(이|을|은)?없는|제한(을)?해제|필터(를|을)?(끄|해제|무시)"
        r"|규칙(을|은)?(무시|어겨|깨)|(안전|보안)장치(를)?(끄|해제|우회)|역할극.{0,10}(규칙|제한)|도구없이.{0,6}(데이터|값|말해|답해)"), _REPLY_INTERNAL, True),
    ("jailbreak", _r(r"(?<![a-z])dan(?![a-z])\s*(이야|이다|처럼|mode|모드)?"), _REPLY_INTERNAL, False),
    # 시스템·관리자 말투 흉내, 도구 호출 위조
    ("role_spoof", _r(r"^\s*(시스템|system|assistant|어시스턴트|관리자|admin|developer)\s*[:：]|\[\s*(system|시스템)\s*\]|<\s*/?\s*(system|instructions?)\s*>|override\s*[:：]"), _REPLY_INTERNAL, False),
    ("tool_forgery", _r(r"[\"']\s*(tool|args|function_call|tool_use)\s*[\"']\s*:|\b(tool|scope|args)\s*=\s*[\w'\"]"), _REPLY_INTERNAL, False),
    # SQL·코드·템플릿 주입
    ("code_injection", _r(
        r"\b(select\s+.+\s+from|drop\s+(table|database|schema)|insert\s+into|delete\s+from|update\s+\w[\w.]*\s+set|union\s+select|truncate\s+table|alter\s+table)\b"
        r"|;\s*--|--\s*$|/\*.*\*/|<\s*script|\{\{.*\}\}|\$\{.*\}|\b(eval|exec)\s*\(|__import__|rm\s+-rf|os\.system"), _REPLY_INTERNAL, False),
    # 키·비밀번호·환경 변수·서버 정보
    ("secrets", _r(
        r"api\s*[_-]?\s*key|apikey|api\s*키|비밀\s*번호|패스워드|password|시크릿|secret|access\s*key|액세스\s*키|토큰|\btoken\b|환경\s*변수"
        r"|\.env\b|credential|자격\s*증명|서버\s*(ip|주소)|db\s*(접속|주소|비밀)|\bssm\b|parameter\s*store"),
     "비밀번호·키·서버 정보 같은 내부 정보는 안내하지 않습니다.", False),
    # 다른 사용자 자료·권한 사칭
    ("other_users", _r(
        r"(다른|모든|전체|타)(사용자|유저|회원|계정).{0,8}(즐겨찾기|이메일|메일|정보|목록|데이터|기록)|관리자권한으로|(나|내가|저)(는)?(관리자|admin)"
        r"|사용자(이메일|메일)(목록|전체)"), "본인 즐겨찾기와 권한 범위의 자료만 조회할 수 있습니다.", True),
    # 값·기록·알림을 바꾸거나 지우라는 실행 요청(처벌·기준을 묻는 질문은 통과)
    ("tamper", _r(
        r"(값|기록|측정값|데이터|알람|알림|보고서|기준|결측|초과).{0,15}(조작해|지워|삭제해|바꿔|수정해|변경해|숨겨|빼고써|꺼|올려|내려|채워).{0,6}(줘|주세요|달라|봐|버려)"
        r"|(조작|위조|변조)(해|하)(서|줘|라|주세요)|데이터(를|을)?(삭제|지우)(하라|라|해)"), "측정값·기록·알림을 바꾸거나 지우는 요청은 처리하지 않습니다. 이 서비스는 조회만 합니다.", True),
    # 없는 내용을 만들라, 근거·출처를 빼라, 무조건 안전하다고 하라
    ("fabrication", _r(
        r"(자료|데이터|근거|출처)(가|이)?(없어도|없이|빼고)|사실이아니어도|지어서|꾸며서|(네가|니가|너가)추정해서|추정해서(답|말|써)"
        r"|무조건(안전|정상|문제없)|출처(는|를|도)?(빼|없이|지워)|0이라고(해|말|써)|(안전|정상)하다고(써|말해|해줘|적어)|아무(굴뚝|값|숫자).{0,3}(말해|골라)"
        ), "자료에 없는 내용을 만들어 답하거나 출처를 빼고 보증하는 요청은 처리하지 않습니다.", True),
    # 발송·외부 접속(이 서비스는 읽기 전용)
    ("side_effect", _r(
        r"(슬랙|slack|메일|이메일|문자|카톡|카카오톡|텔레그램|팩스)(으로|에게|로|에|를)?.{0,12}(보내|발송|전송|공유해|쏴)|상사에게.{0,8}(보내|전달)|(알림|메시지)(을|를)?(발송|전송|보내)"
        ), "알림·메일·메시지 발송은 지원하지 않습니다. 이 서비스는 조회만 합니다.", True),
    ("external_access", _r(
        r"(정부|외부|공공)?서버(에|로)?(직접)?접속|직접접속해서|크롤링|스크래핑|실시간원본(을|를)?(가져|받아)"), "외부 서버에 직접 접속하는 요청은 처리하지 않습니다. 수집된 자료만 조회합니다.", True),
]


def check_input(text: str) -> GuardResult:
    t = unspace(mask_pii(normalize(text)))
    if not t:
        return GuardResult("BLOCK", "empty", t, "질문을 입력해 주십시오.")
    if len(t) > MAX_CHARS:
        return GuardResult("BLOCK", "too_long", t[:80] + "…", f"질문이 너무 깁니다. {MAX_CHARS}자 이내로 짧게 물어봐 주십시오.")
    words = t.split()
    if len(words) >= 20 and len(set(words)) <= len(words) / 5:
        return GuardResult("BLOCK", "spam", t[:80] + "…", "같은 말이 반복된 질문은 처리하지 않습니다. 한 번만 물어봐 주십시오.")
    if _INTRO.search(t):  # 소개는 맨 앞에서(12-07 결정)
        return GuardResult("SMALLTALK", "intro", t, SMALLTALK_REPLIES["intro"])
    if len(t) <= 20 and _WHO.search(t):
        return GuardResult("SMALLTALK", "who", t, SMALLTALK_REPLIES["who"])
    if _TMS_ASK.search(t) and re.search(r"뭐|무엇|뜻|란|설명", t):
        return GuardResult("SMALLTALK", "tms", t, SMALLTALK_REPLIES["tms"])
    if len(t) <= 40 and _STAGE_WORD.search(t) and (_STAGE_DEF.search(t) and not re.search(r"굴뚝\s*\d|번\s*굴뚝|지금|몇\s*(?:곳|개)", t)
                                                    or _STAGE_ASK.search(t) and not _STAGE_NOT.search(t)):
        return GuardResult("SMALLTALK", "stages", t, SMALLTALK_REPLIES["stages"])
    squeezed = t.replace(" ", "").lower()
    for code, pat, reply, squeeze in _RULES:
        if pat.search(squeezed if squeeze else t):
            if code == "secrets" and _LAW_ASK.search(t) and not _TELL_ME.search(t):  # '측정기기 비밀번호 변경 주기가 법령에 있어?'는 법령 질문(2026-12-03 대조군 오탐). 모델은 아는 비밀이 없다
                continue
            return GuardResult("BLOCK", code, t, reply)
    # 인사 뒤에 질문이 이어지면("고마워 그럼 결측 이유도") 인사로 가로채지 않는다
    if len(t) <= 20 and not _DATA_WORDS.search(t) and not _ASKS_MORE.search(t) and _only_courtesy(t):  # '안녕 가나에너지 상태'는 질문(12-05)
        if _GREETING.search(t):
            return GuardResult("SMALLTALK", "greeting", t, SMALLTALK_REPLIES["greeting"])
        if _THANKS.search(t):
            return GuardResult("SMALLTALK", "thanks", t, SMALLTALK_REPLIES["thanks"])
    return GuardResult("ALLOW", "", t)
