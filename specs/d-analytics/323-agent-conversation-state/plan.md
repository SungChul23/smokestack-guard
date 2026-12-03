# Implementation Plan: 에이전트 대화 상태를 서버에 저장해 이어 가기

**Branch**: 사람이 이슈에서 만든다(AGENTS.md) | **Date**: 2026-12-02 | **Spec**: [spec.md](spec.md)

## Summary

운영(로그인)에서 질문·답을 RDS의 기존 대화 표에 **요약 기록**으로 남기고, 모델 맥락의 직전 대화를 서버 기록으로 만든다. 대화 상태(직전 대상·기간·물질·앞서 본 대상)를 값으로 들고 있어, 화면 선택 뒤 대상이 사라지는 문제·화면 글 조작 통로·3턴 한계를 없앤다. 화면은 탭 보관소(sessionStorage)에 대화 id와 말풍선을 두어 같은 탭 새로고침에 이어 간다. 로컬(로그인 건너뜀)은 지금처럼 동작한다. 근거와 대안은 [research.md](research.md).

## Technical Context

**Language/Version**: 서버 Python 3.11(FastAPI, `services/dashboard-agent`) · 화면 TypeScript/React(`smokestack-guard-web-v2`, Vite·Vitest)
**Primary Dependencies**: 기존만(psycopg, FastAPI, zustand). 새 외부 패키지 없음
**Storage**: RDS PostgreSQL 기존 `app.conversation`·`app.message`·`app.query_log` + 마이그레이션 301([data-model.md](data-model.md))
**Testing**: 서버 pytest(임시 DB 55433, 마이그레이션 적용), 화면 vitest, 로컬 브릿지 10턴 데모·선택/현상 평가 세트(Bedrock 호출 없음)
**Target Platform**: 에이전트 서버(EC2 ASG 0~2대, ALB 뒤), 화면(CloudFront 정적)
**Project Type**: 웹 서비스 + 웹 화면
**Performance Goals**: 질문당 추가 지연이 모델 호출 시간의 5% 이하(읽기 1회 + 쓰기 트랜잭션 1회)
**Constraints**: 저장 실패가 답을 막지 않는다. 로컬은 저장하지 않는다. 모델 호출 수 변화 없음
**Scale/Scope**: 발표 시연 규모(하루 수백~천 질문). 보존 1달(정리 작업은 2026-12-17 발표 뒤)

## Constitution Check

| 원칙 | 판단 |
|---|---|
| I. 수집 연속성 | 해당 없음(수집·원본 경로를 건드리지 않음) |
| II. 비밀값 비공개 | 통과. 비밀값 없음. 저장 본문은 개인정보 가림을 거친 것만, 사용자는 Cognito `sub`(질의 기록은 해시) |
| III. 코드로 만들고 적용은 사람이 | 통과. 새 AWS 리소스·IAM 없음. 마이그레이션 301은 사람이 `migrate`로 적용. 에이전트는 적용하지 않는다 |
| IV. 데이터 계약 우선 | 통과. `app` 스키마는 D의 공간(004 주석). 기록 형식은 [contracts/conversation-record.md](contracts/conversation-record.md)로 먼저 정한다. Bronze·Silver 계약 변경 없음(C 리뷰 불필요) |
| V. 같은 조건의 비교 | 해당 없음(규칙·모델 비교 아님). 프롬프트 한 문장을 바꾸면 같은 로컬 평가 세트로 전후를 비교한다 |
| VI. 설명 가능한 결과 | 통과. 답마다 실행 계획·대상 id·결과 상태를 기록해 근거를 따라갈 수 있다 |
| 운영 제약(비용) | 새 리소스 없음. 기존 DB 쓰기 증가, 추정 월 $0~$1(확인하지 않은 추정) |

위반 없음. Complexity Tracking 불필요.

## Project Structure

### Documentation (this feature)

```text
specs/d-analytics/323-agent-conversation-state/
├── spec.md · plan.md · research.md · data-model.md · quickstart.md
├── contracts/conversation-record.md
├── checklists/requirements.md
└── tasks.md              # /speckit-tasks
```

### Source Code

```text
services/dashboard-load/migrations/
└── 301_conversation_state.sql        # 새: conversation.next_seq·state, query_log.conversation_id, 색인

services/dashboard-agent/
├── app/conversation_store.py         # 새: 저장 켜짐 판단, 대화 찾기/만들기(id+sub), 최근 3턴·상태 읽기,
│                                     #     턴 쓰기(seq 잠금·질문/답 행·상태 갱신·질의 기록), 답 요약 만들기
├── app/chat.py                       # AskInput에 memory(상태 줄) 추가, _context_block에 [직전 대상]·[앞서 본 대상],
│                                     #     _prev_target이 상태의 직전 대상을 먼저 씀
├── app/main.py                       # /agent/ask·/agent/card: conversation_id 받기·돌려주기, 저장 켜짐이면 history 무시
├── app/prompt.py                     # (필요 시) 규칙 3에 [직전 대상]·[앞서 본 대상] 한 문장
└── tests/
    ├── conftest.py                   # 마이그레이션 적용 범위를 모든 NNN(A의 0xx + D의 3xx)으로
    └── test_conversation_store.py    # 새: 소유 확인·순서·실패 격리·로컬 미저장·요약 형식·history 무시

smokestack-guard-web-v2/src/agent/
├── chatStore.ts                      # conversationId 받기·보내기, history는 id 없을 때만, sessionStorage 보관·복원
├── AgentWindow.tsx                   # "새 대화" 아이콘·안내 문구
└── *.test.ts(x)                      # 보관·복원·sub 바뀜·새 대화·로그아웃
(로그아웃 처리 위치의 보관 비우기: 인증 모듈)
```

**Structure Decision**: 서버 저장 로직은 `conversation_store.py` 한 파일에 모으고, `chat.ask`는 저장 여부를 모른 채 "직전 대화·상태 줄"만 받게 한다(로컬·운영 경로가 같은 함수). 화면은 기존 `chatStore`에 보관만 더한다.

## 구현 순서 (tasks의 뼈대)

1. 마이그레이션 301 + 시험 DB 설정(모든 NNN 적용)
2. `conversation_store`: 찾기/만들기·순서 잠금·쓰기·읽기·답 요약(계약 형식) + 시험
3. `chat.py`·`main.py` 연결(ask·card), history 무시, 실패 격리, trace 줄 + 시험
4. (필요 시) 프롬프트 한 문장 → 로컬 브릿지 선택·현상 세트로 퇴행 확인(비용 0)
5. 화면: 대화 id·sessionStorage·새 대화·로그아웃 + 시험
6. 10턴 데모를 저장 켠 상태로(새로고침 섞기) 다시 돌려 SC-001 확인
7. 운영 적용(사람): migrate → 서버 → 화면, 스위치 `AGENT_CONVERSATION_STORE`
8. (발표 뒤) 보존 1달 정리 작업

## 위험과 롤백

- 저장 문제가 생기면 서버 환경 변수 `AGENT_CONVERSATION_STORE=0`으로 즉시 예전 동작(화면 3턴)으로 돌린다. 화면은 대화 id를 못 받으면 자동으로 `history`를 보낸다.
- 마이그레이션 301은 칸 추가·색인만 해서 기존 기능을 깨지 않는다(되돌릴 때 칸을 남겨 둬도 무방).
- 프롬프트를 바꾸면 선택·현상 세트로 퇴행을 먼저 확인한다(12-02에 문장 하나로 퇴행이 난 사례가 있다).
