# Research — Spec 323 대화 상태 저장

모든 결정은 2026-12-02 사용자와의 논의와 저장소 코드 확인에 근거한다.

## R1. 저장 위치
- **Decision**: 운영 DB(RDS PostgreSQL)의 기존 `app.conversation`·`app.message`·`app.query_log`(마이그레이션 004)를 쓰고, 칸은 마이그레이션 301(D 대역)로 더한다.
- **Rationale**: 표가 이미 있고, 에이전트 서버 역할 `tms_app`에 `app` 스키마 전체 SELECT·INSERT·UPDATE·DELETE 권한이 있다(004:56). 즐겨찾기·리포트 스냅숏 같은 앱 데이터와 한곳에 있고, 나중 분석(사과율·폼으로 끝난 비율)이 SQL로 된다. 새 인프라·IAM이 없다.
- **Alternatives**: 서버 메모리(서버 0~2대·재시작에서 깨짐, 부적합), Redis/ElastiCache(새 인프라, 휘발성이라 기록용 RDS가 또 필요, 월 약 $6~$40 추정), DynamoDB(서버리스·요금 거의 0이지만 새 표·IAM·VPC 엔드포인트, 분석은 S3·Athena 경유). 요금 차이가 거의 없어 "일이 적고 분석이 쉬운 곳"으로 정했다.

## R2. 사용자 식별과 소유 확인
- **Decision**: `user_sub`는 `app/auth.py`가 검증한 Cognito access 토큰(서명·만료·발급자·token_use·client_id)에서만 꺼낸다. 대화는 언제나 `conversation_id AND user_sub`로 찾고, 없으면 새 대화를 만든다(오류를 보이지 않는다).
- **Rationale**: 요청 본문의 값으로 사용자를 정하지 않으므로 남의 대화를 읽거나 이어 쓸 길이 없다. 대화 id는 `secrets.token_urlsafe`(추측 불가)로 서버가 만든다.
- **Alternatives**: 대화 id만으로 찾기(남의 id로 접근 가능, 거부), 화면이 sub를 보내기(조작 가능, 거부).

## R3. 로컬에서 저장하지 않기
- **Decision**: `AUTH_DISABLED=1`이거나 `sub == "local-dev"`이면 저장·읽기를 하지 않고, 지금처럼 요청의 `history`(직전 3턴 글)로 동작한다. 운영에서 끄는 스위치 `AGENT_CONVERSATION_STORE=0`도 둔다(문제 시 즉시 예전 동작).
- **Rationale**: 로컬 기록이 운영 DB를 더럽히지 않고, 로컬 브릿지 시험·평가 도구가 그대로 돈다(SC-006).

## R4. 턴 순서 보장(탭 복제·서버 2대)
- **Decision**: 대화 행에 `next_seq`를 두고 `UPDATE … SET next_seq = next_seq + 2 … WHERE conversation_id = %s AND user_sub = %s RETURNING next_seq`로 질문·답 두 번호를 한 번에 받는다(행 잠금으로 직렬화). 같은 트랜잭션에서 질문·답 행을 넣고 상태를 갱신한다.
- **Rationale**: 같은 대화에 동시 요청이 와도 번호가 겹치거나 빠지지 않는다. 탭 복제는 같은 대화로 두기로 했다(사용자 결정).
- **Alternatives**: `max(seq)+1`(경합 시 PK 충돌 재시도 필요), 탭 복제 감지 후 대화 가르기(범위 밖).

## R5. 답 요약 기록(근거) 형식
- **Decision**: 답 행의 `evidence`(jsonb)에 실행 계획(도구·칸·실제 대상 id), 결과 상태·제목, **보여 준 대상 상위 10개(id·이름·핵심 값)**, 폼(카드·빈 칸·말한 값)·후보(옵션·사용자가 고른 것), 꼬리물기 카드, 화면 선택 사용 여부를 넣는다. 결과 표 전체 행은 넣지 않는다. 형식은 `contracts/conversation-record.md`.
- **Rationale**: 10턴 데모에서 "보여 준 대상 목록"으로 1위·3위를, "앞서 본 대상"으로 4턴 전 대상을 맞게 찾았다. 폼 턴 기록이 비면 다음 맥락에 의미 없는 줄("→ {} → [None]")이 들어갔다 → 폼·후보 턴도 무엇을 물었는지 남긴다.

## R6. 모델 맥락 만들기
- **Decision**: 저장이 켜진 대화에서는 요청의 `history`를 무시하고, 서버 기록의 최근 3턴(질문 → 도구·칸 → 결과 요약)으로 `[직전 대화]`를 만든다. 대화 상태에서 `[직전 대상] 가나에너지(주) 굴뚝 1`과 `[앞서 본 대상] …`(최근 순, 최대 5개) 줄을 더한다.
- **Rationale**: 조작 통로 차단(SC-003), 대상을 글이 아니라 값으로 준다. 두 후보 선택(`_prev_target`)도 상태의 직전 대상을 먼저 쓴다.
- **Note**: 프롬프트 규칙 3에 "[직전 대상]·[앞서 본 대상] 줄을 쓴다"는 한 문장이 필요할 수 있다. 바꾸면 로컬 브릿지 평가(선택·현상 세트)로 퇴행을 확인한다.

## R7. 화면 보관
- **Decision**: 탭 단위 보관소(sessionStorage)에 `{sub, conversationId, messages}`를 둔다. 메시지는 최근 40개, 그래프 시계열(`summary.series`·`summary.chart.stacks`) 같은 큰 칸은 빼고 저장한다. 보관·읽기 실패는 무시한다.
- **Rationale**: 같은 탭 새로고침에 이어지고 탭을 닫으면 사라진다(사용자 결정). localStorage는 공용 PC에 가리지 않은 원문이 남아 거부.
- **화면이 보내는 것**: 대화 id가 있으면 `{message, context, conversation_id}`만, 없으면(첫 질문·로컬) 지금처럼 `history`도 함께. 서버가 저장을 안 하면 대화 id를 돌려주지 않으므로 로컬은 계속 `history`를 보낸다.

## R8. 카드·후보 턴 기록
- **Decision**: `/agent/card` 요청에 `conversation_id`를 더해, 카드 실행·두 후보 중 고른 것도 같은 형식의 턴으로 남긴다(질문 칸에는 화면이 보낸 요약 글: 예 "가나에너지(주) 굴뚝 1 (아까 본 곳)").

## R9. 보존 1달
- **Decision**: 정리 SQL(`last_at < now() - interval '30 days'`인 대화의 메시지·대화 삭제)을 계약에 적고, 실행 방식(서버 시작 시 하루 1번 또는 A의 예약 작업)은 **발표(2026-12-17) 뒤** 정한다. 그 전에는 1달 지난 대화가 생기지 않는다.

## R10. 실패 격리
- **Decision**: 읽기·쓰기는 각각 try/except로 감싸 실패하면 trace에 "대화 기록 실패(이유)"를 남기고 답은 그대로 낸다. 쓰기는 답을 만든 뒤에 한다(사용자 응답을 막지 않는다).
