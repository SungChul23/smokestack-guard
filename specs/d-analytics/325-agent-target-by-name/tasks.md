# Tasks: 325 대상은 이름으로만 + 혼동 정리

계획은 [spec.md](spec.md)의 요구 순서를 따른다(작은 변경이라 plan은 이 문서와 spec으로 대신한다).

## 서버 (services/dashboard-agent)
- [X] T001 [US1] 모델 범위에서 stack_selected·site_selected 제거, 판정 상태 범위도 이름만 — `app/tools/llm_schema.py`
- [X] T002 [US1] 프롬프트 규칙 3 단순화, 규칙 4 문구, 규칙 12·14를 도구 설명으로, 번호 정리 — `app/prompt.py`
- [X] T003 [US1] 맥락에서 화면 선택 줄, 선택 대체 실행, 두 후보 고르기, 선택 안내 문장 제거 — `app/chat.py`
- [X] T004 [US1] 직전 대화의 대상 id를 이름으로(`_named_args`) — `app/chat.py`
- [X] T005 [US3] why_empty를 모델 도구에서 제거(카드 별칭 유지) — `app/tools/plan_call.py`, `llm_schema.py`
- [X] T006 [US3] 도구 설명 경계 정리(attention 기간·N%, gaps 묶음, site 묶음, 판정 이력·성능 질문) — `llm_schema.py`
- [X] T007 [US3] 연결 요약의 확률·비율 혼동 막기(`_prob_mixups`, 규칙 8) — `app/compose.py`
- [X] T008 시험 정리: 선택 시험을 새 동작 시험으로, 대화 기록 시험 데이터를 이름 범위로, 스냅숏 갱신 — `tests/`

## 웹 (smokestack-guard-web-v2)
- [X] T009 [US2] 질문 때 화면 선택을 보내지 않음 — `src/agent/chatStore.ts`
- [X] T010 [US2] 서랍 '이 굴뚝으로 묻기' → askNonce → 입력칸 회색 제안(Tab·→·넣기, 첫 질문까지) — `SiteDetailDrawer.tsx`, `DashboardApp.tsx`, `AgentWindow.tsx`
- [X] T011 [US2] 시험: 선택 미전송, 회색 제안 — `cards/cardStore.test.ts`, `AgentWindow.ghost.test.tsx`

## 확인
- [X] T012 로컬 평가 도구의 맥락을 서버와 같게(화면 선택 줄 제거) — `scripts/eval_toolcall/run_eval.py`(로컬 전용)
- [X] T013 로컬 브릿지: 애매 질문 22/22, 판정 17/17(정답표 2개 갱신), 고정 50/50, 상황형 24/24, 이어 보기 23/23, 복합 20/20, 기본 '경고' 5/5
- [X] T013a 시험에서 발견: 모델이 폼을 도구 이름(decision_status)으로 연다 → 화면 카드(decision·alert_cause)로 바꿔 보냄 + 카탈로그 별칭
- [ ] T014 (사용자 승인 뒤) 실제 Haiku 기준선 비교

## 대상 추적 보강(2026-12-04, 같은 묶음)
- [X] T015 겹치는 굴뚝 번호: 화면(대시보드 API)과 같은 규칙 '15-2'로 모든 경로 통일(`site_screen_codes`·`target_of`), 번호만 말하면 되묻기
- [X] T016 직전 대상·보여 준 대상·다시 본 표의 이름 → id 정확 매칭(이름 해석을 거치지 않음), 실행한 대상 id를 기록
- [X] T017 표 다시 보기 = 답했던 시각으로 재현(판정 조회도 그 시각까지)
- [X] T018 불러오기 = 맥락 새로(결정 A, resume), 다시 연 표만 '[다시 본 표 N]'으로 맥락에. 지금 대화는 목록에서 다시 불러오지 않음
- [X] T019 '[본 대상 순서]'(처음 본 순서), 1행 목록도 보여 준 대상, 값은 괄호, 맥락 줄 상한 10
- [X] T020 도구 설명: 번호만 말하면 직전 사업장, '1-2'는 그대로, 기간만 말하면 평균, 폼 칸은 영문, 이어 보기에서 물질 바꾸기
- [X] T021 불변 조건 시험(`tests/test_invariants.py`, 조건 9개, 무작위 300 시드 × 20단계 통과)
- [X] T022 사용자 흉내 시나리오 16개 × 3회(`tests/test_scenarios_bridge.py`, 로컬 브릿지): 1차 7건·2차 3건 고침 → 3차 위반 0, 걸렸던 장면 모두 의도대로
