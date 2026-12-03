# Tasks: 에이전트 대화 상태를 서버에 저장해 이어 가기 (Spec 323)

**Input**: [plan.md](plan.md) · [spec.md](spec.md) · [data-model.md](data-model.md) · [contracts/conversation-record.md](contracts/conversation-record.md) · [research.md](research.md) · [quickstart.md](quickstart.md)
**저장소 두 곳**: 서버 `Final_team_pjt`(경로 `services/…`), 화면 `smokestack-guard-web-v2`(경로 `web-v2:src/…`)
**시험**: spec의 성공 기준(SC-001~006)이 시험으로 확인되어야 하므로 시험 작업을 넣는다. 모델 호출은 모두 로컬 브릿지(비용 0). 서버 시험 DB는 임시 컨테이너 55433(`TEST_PG_PORT=55433`), 사용자 DB(55432)는 쓰지 않는다.
**규칙**: AI는 마이그레이션을 운영 DB에 적용하지 않는다(사람이 `migrate`). 커밋은 사용자가 요청할 때만.

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup

- [X] T001 마이그레이션 `services/dashboard-load/migrations/013_conversation_state.sql` 작성(009 → 011 → 013: A의 009_ml·010_ml_shap(019)·011_ops_views·012_ops_reader_connections(020)과 겹쳐 바꿈): `app.conversation`에 `next_seq integer NOT NULL DEFAULT 0`·`state jsonb NOT NULL DEFAULT '{}'` 추가, 색인 `(user_sub, last_at DESC)`, `app.query_log`에 `conversation_id text NULL` 추가. `ADD COLUMN IF NOT EXISTS`·`CREATE INDEX IF NOT EXISTS`로 여러 번 실행해도 안전하게. 새 표를 만들지 않으므로 GRANT 추가 없음(004의 `GRANT … ON ALL TABLES IN SCHEMA app TO tms_app`이 이미 있음)
- [X] T002 서버 시험 DB가 마이그레이션 001~014를 모두 적용하도록 `services/dashboard-agent/tests/conftest.py`의 `MIGRATIONS.glob("00[1-6]_*.sql")`를 넓힌다(007·008도 함께 적용됨을 확인)

---

## Phase 2: Foundational (모든 이야기의 바탕)

- [X] T003 `services/dashboard-agent/app/conversation_store.py` 새로 만들기 — 저장 켜짐 판단 `store_enabled(sub)`: `AUTH_DISABLED=1`이거나 `sub`가 없거나 `"local-dev"`이거나 `AGENT_CONVERSATION_STORE=0`이면 False
- [X] T004 `conversation_store.py`에 `open_conversation(conn, sub, conversation_id) -> (id, state, is_new)`: `WHERE conversation_id=%s AND user_sub=%s`로만 찾고, 없거나 남의 것이면 `secrets.token_urlsafe(18)`로 새 대화를 만든다(오류를 보이지 않음)
- [X] T005 `conversation_store.py`에 `summarize_answer(out, plan) -> dict`: 계약 2절 형식(`route`·`plan`·`result{status,title,n_rows}`·`shown` 최대 10개 `{rank,id,label,value}`·`form`·`pick`·`next`·`used_selection`). `id`는 행의 `stack_key`(없으면 `site_id`), `label`은 `subject`(없으면 사업장 이름), 결과 표 전체 행·시계열은 넣지 않는다
- [X] T006 `conversation_store.py`에 `load_context(conn, conversation_id) -> (history, memory_lines)`: 최근 3턴(질문·답 쌍)을 계약 3절 글로 만들고(폼·후보 턴은 "(폼으로 물음: 카드, 빈 칸, 말한 값)" 한 줄), 상태에서 `[직전 대상] …`·`[앞서 본 대상] …`(최근 순 최대 5) 줄을 만든다. 질문 200자·호출 칸 300자·결과 700자 상한 유지
- [X] T007 `conversation_store.py`에 `write_turn(conn, conversation_id, sub, question_masked, selected, source, answer_text, evidence, status, query_log)`: 한 트랜잭션에서 `UPDATE app.conversation SET next_seq = next_seq + 2, last_at = now() WHERE conversation_id=%s AND user_sub=%s RETURNING next_seq`로 번호를 받고, 질문 행(seq 2k, `evidence={selected, source}`)·답 행(seq 2k+1, 답 문장은 `mask_pii` 한 번 더)을 넣고, 상태(`last_target`·`last_period`·`last_pollutant`·`last_tool`·`recent_targets` 최대 5, 중복 없음)를 갱신하고, `app.query_log`(`user_sub_hash`=sub의 sha256, `route`·`interpretation`·`latency_ms`·`tokens`·`conversation_id`)를 넣는다. 폼·차단·오류 턴은 상태를 바꾸지 않는다
- [X] T008 `services/dashboard-agent/tests/test_conversation_store.py`: T004~T007 단위 시험(새 대화 생성, 남의 id → 새 id, 요약 형식·10개 상한, 상태 갱신, 폼 턴 기록 문장, 같은 대화 동시 쓰기 2건의 seq가 겹치지 않음)

**Checkpoint**: 저장 계층이 혼자서 시험을 통과한다

---

## Phase 3: User Story 1 — 같은 탭 새로고침에도 이어진다 (P1) 🎯 MVP

**Goal**: 운영 로그인에서 대화 id를 주고받고, 화면이 탭 보관소에서 되살린다
**Independent Test**: 질문 2턴 → 새로고침(보관에서 복원) → "SOx로 바꿔서"가 직전 대상·기간을 이어받는다

- [X] T009 [US1] `services/dashboard-agent/app/main.py`: `AskRequest`에 `conversation_id: str | None`, `ask_agent`에서 `store_enabled(sub)`이면 `open_conversation` → `load_context`로 history·memory를 만들고 `ask()`에 넘김 → 답 뒤 `write_turn` → 응답에 `conversation_id`. 저장 꺼짐이면 지금 그대로(응답에 `conversation_id` 없음)
- [X] T010 [US1] `services/dashboard-agent/app/chat.py`: `AskInput`에 `memory: list[str]` 추가, `_context_block`이 `[화면에서 선택한 대상]` 다음 줄에 memory 줄을 넣는다(없으면 아무것도 넣지 않음 — 로컬 맥락은 지금과 같아야 함)
- [X] T011 [P] [US1] `web-v2:src/agent/chatStore.ts`: 응답의 `conversation_id`를 상태에 두고 다음 질문에 보낸다. 대화 id가 있으면 `history`를 보내지 않고, 없으면(첫 질문·로컬) 지금처럼 보낸다
- [X] T012 [US1] `web-v2:src/agent/chatStore.ts`: sessionStorage 키 `moki.chat.v1`에 `{sub, conversationId, messages}` 보관(메시지 최근 40개, `summary.series`·`summary.chart.stacks` 제외), 시작 시 복원. 읽기·쓰기 실패는 무시
- [X] T013 [P] [US1] 서버 시험 `services/dashboard-agent/tests/test_chat_store_flow.py`: 운영 사용자로 2턴 → 응답의 대화 id로 3턴째 "SOx로 바꿔서"(가짜 모델) → 모델 입력에 `[직전 대상]`과 직전 턴 요약이 들어 있음
- [X] T014 [P] [US1] 화면 시험 `web-v2:src/agent/chatStore.test.ts`: 대화 id 저장·전송, id 있을 때 history 미전송, 보관 → 새 저장소에서 복원, 40개 상한·시계열 제외

**Checkpoint**: 새로고침 이어 가기가 서버·화면 시험으로 확인된다

---

## Phase 4: User Story 2 — 모델은 서버 기록만 본다 (P1)

**Goal**: 화면이 보낸 글은 쓰지 않고, 직전 대상·앞서 본 대상을 값으로 준다. 카드·후보 턴도 기록한다
**Independent Test**: 조작된 history를 함께 보내도 모델 입력에 없음. 4턴 전 대상을 "처음에 본 굴뚝"으로 찾음

- [X] T015 [US2] `services/dashboard-agent/app/main.py`: 저장 켜짐이면 `req.history`를 버린다(trace에 "직전 대화: 서버 기록 N턴")
- [X] T016 [US2] `services/dashboard-agent/app/chat.py`: `_two_way_pick`·`_prev_target`이 memory로 받은 직전 대상(id)을 먼저 쓰고, 없으면 지금처럼 history에서 찾는다(`AskInput.prev_target: tuple[str,str] | None`)
- [X] T017 [US2] `services/dashboard-agent/app/main.py`: `CardRequest`에 `conversation_id`·`summary` 추가, `/agent/card`도 저장 켜짐이면 `write_turn`(source=카드 출처, 질문 칸=summary, 두 후보 중 고른 실행이면 `pick.chosen`) 후 응답에 `conversation_id`
- [X] T018 [P] [US2] `web-v2:src/agent/chatStore.ts`: `postPlan`·`pickTarget`(runPlan)이 `conversation_id`와 사용자에게 보인 요약 글을 함께 보낸다
- [X] T019 [P] [US2] 서버 시험 `services/dashboard-agent/tests/test_chat_store_flow.py`: (a) 조작된 history가 모델 입력에 0번 (b) 순위 → "1위 굴뚝"이 `shown` 1위 (c) 4턴 전 대상이 `[앞서 본 대상]`에 있음 (d) 화면 선택 답 뒤 새 굴뚝 + "그 굴뚝" → 두 후보 (e) 카드 턴 기록
- [X] T020 [US2] (필요할 때만 — 2026-12-02 판단: 불필요. 저장 켠 10턴 데모에서 모델이 [직전 대상]·[앞서 본 대상] 줄을 프롬프트 변경 없이 썼다) `services/dashboard-agent/app/prompt.py` 규칙 3에 "[직전 대상]·[앞서 본 대상] 줄이 있으면 직전 대화의 대상은 그것이다" 한 문장. 바꾸면 로컬 브릿지로 `scripts/eval_toolcall/run_eval.py --set selection`과 `generated/phen.json`을 다시 돌려 12-02 결과보다 나빠지지 않는지 확인(Bedrock 호출 없음)

---

## Phase 5: User Story 3 — 다른 사람 대화와 섞이지 않는다 (P1)

**Goal**: 대화 id + 사용자로만 찾고, 화면은 사용자가 바뀌면 보관을 지운다
**Independent Test**: B의 로그인으로 A의 대화 id를 보내면 새 대화

- [X] T021 [P] [US3] 서버 시험 `services/dashboard-agent/tests/test_chat_store_flow.py`: 사용자 B가 A의 대화 id → 응답 id가 다르고 A의 기록이 맥락에 없음, A의 행이 바뀌지 않음
- [X] T022 [US3] `web-v2:src/agent/chatStore.ts`: 복원할 때 보관의 `sub`가 지금 로그인 sub(`auth.user.profile.sub`)와 다르면 지운다. `web-v2:src/App.tsx` 로그아웃(`auth.removeUser()` 앞)에서 보관을 지운다
- [X] T023 [P] [US3] 화면 시험: sub가 다르면 복원하지 않음, 로그아웃 때 비움

---

## Phase 6: User Story 4 — "새 대화" 버튼이 분명하다 (P2)

- [X] T024 [US4] `web-v2:src/agent/AgentWindow.tsx`: "새 대화" 아이콘을 새로고침(↻)과 다른 모양(새 글 아이콘)으로, 안내를 "화면에서 지우고 새로 시작합니다. 이전 대화는 서버에 보존 기간(1달) 동안 남습니다"로. `resetChat`이 보관과 대화 id를 함께 비운다(`web-v2:src/agent/chatStore.ts`)
- [X] T025 [P] [US4] 화면 시험 `web-v2:src/agent/AgentWindow.test.tsx`: 버튼 안내 문구, 누르면 보관·대화 id가 비고 다음 질문에 id가 없음

---

## Phase 7: User Story 5 — 로컬은 지금처럼 (P2)

- [X] T026 [P] [US5] 서버 시험: `AUTH_DISABLED=1`(sub `local-dev`)과 `AGENT_CONVERSATION_STORE=0`에서 `app.message`·`app.query_log` 행이 0건이고, 요청의 history로 이어지며, 응답에 `conversation_id`가 없다
- [X] T027 [US5] 기존 서버 시험 전체·`scripts/eval_toolcall` 로컬 실행이 바꾸지 않고 통과하는지 확인(SC-006)

---

## Phase 8: Polish & Cross-Cutting

- [X] T028 서버 시험: DB 쓰기·읽기를 실패하게 해도 답이 나오고 trace에 "대화 기록 실패"가 남는다(SC-004)
- [X] T029 10턴 데모를 저장 켠 상태로 다시 돌린다(4턴·8턴 뒤 화면 보관에서 되살리기 흉내, 로컬 브릿지): 10턴 모두 12-02 데모와 같은 대상(SC-001). 결과를 바탕화면 `대화이어가기_데모_10턴_저장_2026MMDD.md`로 (2026-12-02: 10턴 모두 같은 대상, 7턴 두 후보는 서버 저장 직전 대상으로. 데모에서 찾은 '앞서 본 대상' 이름 중복을 고치고 시험 추가)
- [X] T030 서버 시험 전체(1227+), 화면 시험(`npx vitest run`, 기존 실패 8개 외 새 실패 0), 타입 검사·린트
- [X] T031 [P] `services/dashboard-agent/README.md`에 대화 저장(스위치 `AGENT_CONVERSATION_STORE`, 로컬 미저장, 운영 적용 순서) 한 절. spec 321 FR-10에 "대화 내역 저장(DB)은 spec 323" 연결
- [X] T032 운영 적용 안내만 작성(사람이 실행): `run_dashboard_load.py migrate --dry-run` → `migrate` → 서버 배포 → 화면 배포 → 로그인 2턴·새로고침 확인. **운영 질문으로 확인할 때는 Bedrock 요금이 생기므로 질문 수·예상 비용을 먼저 알리고 동의를 받는다**
- [ ] T033 (2026-12-17 발표 뒤) 보존 1달 정리 작업: data-model의 정리 SQL 실행 방식(서버 하루 1번 또는 A의 예약 작업) 결정 후 구현

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 → (US1 → US2) → US3·US4·US5(서로 독립) → Polish
- US2는 US1의 대화 id 흐름(T009·T011) 위에 얹는다. US3·US4·US5는 US1 뒤면 어느 순서든 된다
- T020(프롬프트)은 T019 결과를 보고 필요할 때만

## Parallel Opportunities

- 화면 작업(T011·T012·T014, T018, T022·T023, T024·T025)은 서버 작업과 다른 저장소라 나란히 할 수 있다
- 시험 작업 [P]는 같은 파일을 쓰더라도 이야기별 함수로 나눠 함께 쓸 수 있다(T013·T019·T021·T026은 `test_chat_store_flow.py`의 다른 시험 함수)

## Implementation Strategy

- **MVP = Phase 1·2 + US1**: 운영에서 대화 id로 이어 가기. 여기까지만으로도 새로고침 문제가 해결된다
- 다음 US2(조작 차단·앞서 본 대상) → US3(섞임 방지 시험·화면 정리) → US4·US5 → Polish
- 각 단계 끝에 서버·화면 시험을 돌리고, 프롬프트를 바꾸면 로컬 브릿지 평가로 퇴행을 확인한다
