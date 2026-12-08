---
description: "Task list for 021 AI 예측 화면 실데이터 연결"
---

# Tasks: AI 예측 화면 실데이터 연결

**Input**: `specs/a-platform/021-forecast-api/` (spec.md, plan.md, research.md, data-model.md, contracts/forecasts-latest.md, quickstart.md)

**Tests**: 포함한다. plan의 Testing(`tests/test_forecasts.py`)과 SC-006(기존 시험 통과)이 요구한다. 시험을 먼저 쓰고 실패를 확인한 뒤 구현한다.

**Organization**: 사용자 이야기별. US1·US2는 P1, US3는 P2. API는 이 저장소(`services/dashboard-api`), 화면은 별도 저장소 v3(AI Studio 프롬프트).

**사람 작업 표시**: `(사람)`이 붙은 작업은 AI가 실행하지 않고 명령·확인 방법만 안내한다(배포·운영 DB·AI Studio).

## Phase 1: Setup

- [X] T001 기존 시험 기준선: `services/dashboard-api`에서 `uv run --no-project --with-editable '.[dev]' pytest -q` 전체 통과 수를 기록한다(SC-006 비교 기준). 결과를 이 파일 Notes에 적는다
- [X] T002 [P] `services/dashboard-api/app/forecasts.py` 뼈대 생성: 모듈 설명 문자열(A 담당, spec 021, 계약 `specs/a-platform/021-forecast-api/contracts/forecasts-latest.md`), `router = APIRouter(prefix="/api")`, `log = logging.getLogger("tms.api.forecasts")`, `from app.dashboard import Conn, SHORT, _cached, _rows, sigungu_of, stack_keys, STACK_SQL` (D의 `dashboard.py`는 고치지 않는다)
- [X] T003 `services/dashboard-api/app/main.py`에 `from app import forecasts` 와 `app.include_router(forecasts.router)  # AI 예측 (A, spec 021)` 한 줄 추가(기존 `dashboard.router` 바로 아래). 다른 줄은 바꾸지 않는다

## Phase 2: Foundational (모든 이야기가 쓰는 SQL·공용 조립)

- [X] T004 `services/dashboard-api/app/forecasts.py`에 SQL 상수 정의(모두 시각 한 점으로 거름, research R2):
  - `LATEST_SQL` = `dashboard.DECISION_LATEST_SQL`과 같은 내용(물질별 `max(measured_at)`), 매개변수 `[list(ITEMS)]`
  - `DECISION_SQL`: `unnest(%s::text[], %s::timestamp[]) AS l(item, at) JOIN ml.decision d ON d.measured_at = l.at AND d.item = l.item` → `stack_key, item, measured_at, ratio_pct, stage, rule, entry_prob_60m, pred_ratio_60m, rules_version, run_id`
  - `CLF_PRED_SQL`: `ml.prediction WHERE measured_at = ANY(%s::timestamp[]) AND slot IN ('nox_clf','sox_clf')` → `stack_key, item, measured_at, model_id, ("values"->>'threshold')::double precision, history_cohort`
  - `SHAP_SQL`: `ml.explanation WHERE measured_at = ANY(%s::timestamp[]) AND slot IN ('nox_clf','sox_clf') AND rank <= 3` → `stack_key, item, rank, feature, value, value_unit, contribution`
  - `SITE_INFO_SQL`: `ref.site si JOIN ref.v_stack st ON st.site_id = si.site_id` → `st.stack_key, si.site_id, si.display_name, si.region_sido, si.region_sigungu, si.address` (좌표 조건 없음)
  - `RUN_SQL`: `SELECT max(finished_at) FROM ml.run WHERE run_id = ANY(%s::text[])`
- [X] T005 `services/dashboard-api/app/forecasts.py`에 순수 함수 `iso_kst(dt) -> str | None`(naive KST → `YYYY-MM-DDTHH:MM:SS`, None → None; timestamptz는 KST로 바꾼 뒤 같은 형식)와 `region_of(sido, sigungu, address) -> str`(`SHORT.get(sido, sido or "기타") + " " + sigungu_of(address, sigungu)`, 시군구가 비면 시도만) 작성
- [X] T006 `services/dashboard-api/tests/test_forecasts.py` 생성: 공용 픽스처(`forecasts`·`dashboard` 캐시 비우기, `test_dashboard.py`의 `FakeConn` 방식으로 SQL 문자열 → 응답 행을 고르는 가짜 연결, `member()` 로그인 대체)와 `iso_kst`·`region_of` 시험

**Checkpoint**: 라우트 없이 모듈 import·순수 함수 시험이 통과한다.

---

## Phase 3: User Story 1 - 관제 요원이 굴뚝의 실제 AI 예측을 본다 (P1) 🎯 MVP

**Goal**: 로그인 회원이 최신 회차의 굴뚝·물질별 판정·확률·임계값·예상 비율·근거를 받는다.

**Independent Test**: `test_forecasts.py`의 조립·라우트 시험 + 배포 뒤 quickstart §3 대조 SQL로 굴뚝 3곳 일치(SC-001).

### Tests (먼저 작성, 실패 확인)

- [X] T007 [P] [US1] `tests/test_forecasts.py`: `build_forecasts` 기본 시험 — 판정 2행(NOx `model_entry`·경고 72.4/0.62, SOx `observation_invalid`·판단 보류 ratio null) + 분류 예측(NOx `N5.2-C`, threshold 0.481, `complete`) + 근거 3개(rank 순서 뒤섞어 넣음) → 응답 칸이 계약과 같고, `stage`·`rule` 그대로, null은 null, `shap_top3`가 rank 오름차순, `value_unit` null → `""`, `value` null인 근거는 빠짐, 근거 없는 행은 `[]`
- [X] T008 [P] [US1] `tests/test_forecasts.py`: 화면 키 시험 — `site_id`=사업장 id, `stack_no`=`stack_keys`의 번호(같은 사업장·번호 겹침이면 `"1-2"`), `region`="울산 울주군" 모양. 사업장 정보나 화면 키가 없는 `stack_key`는 빠지고 빠진 수가 결과에 남는다
- [X] T009 [P] [US1] `tests/test_forecasts.py`: 정렬 시험 — "단계: 초과 → 위험 → 경고 → 주의 → 정상 → 판단 보류", 같은 단계는 `ratio_pct` 내림차순(null 뒤), 그다음 `site_id`, `stack_no`, `item`. 같은 `(site_id, stack_no, item)` 중복 없음
- [X] T010 [P] [US1] `tests/test_forecasts.py`: 분류 예측이 없는 행(슬롯 실패) → `threshold`·`model_id`·`history_cohort` null, `shap_top3` `[]`, 나머지 칸은 판정 값 그대로. `pred_ratio_60m`은 NOx·SOx 모두 판정 값 그대로(변환 없음)
- [X] T011 [P] [US1] `tests/test_forecasts.py`: 라우트 시험 — 로그인 없음·회원 아님 거절(`test_dashboard.py::test_routes_need_login_and_membership`과 같은 방식), 정상 응답 묶음 `{as_of, generated_at, rules_version, forecasts}`; `as_of`는 물질별 최신 중 늦은 쪽, `rules_version`은 고유값 `", "` 이음

### Implementation

- [X] T012 [US1] `services/dashboard-api/app/forecasts.py`에 `build_forecasts(decisions, clf_preds, shaps, outcomes, keys, sites) -> tuple[list[dict], int]` 구현(data-model.md "원천 → 응답 칸" 표 그대로): `(stack_key, item)` 사전으로 합치기, 빠진 수 반환, 정렬. `last_outcome`은 outcomes 사전에서 꺼내기만(계산은 T020). `history_ratio` 칸은 넣지 않는다
- [X] T013 [US1] `services/dashboard-api/app/forecasts.py`에 라우트 `@router.get("/forecasts/latest") def forecasts_latest(user: CurrentUser, conn: Conn) -> dict` 구현: LATEST → `_cached("forecasts", latest_tuple, 3600, make)`; `make()`가 `stack_keys(_rows(conn, STACK_SQL))`, `SITE_INFO_SQL`, `DECISION_SQL`, `CLF_PRED_SQL`, `SHAP_SQL`, `RUN_SQL` 실행 후 `build_forecasts` 호출, 묶음 반환. `CurrentUser`는 `app.auth`에서
- [X] T014 [US1] `services/dashboard-api/app/forecasts.py`: 계산할 때 요약 기록 한 줄 `log.info("forecasts built", extra=...)` 또는 기존 `log_activity` 방식으로 `rows`, `dropped_no_site`, `ms`, `as_of`만 남긴다(응답 본문 기록 금지, FR-016)
- [X] T015 [US1] T007~T011 시험 통과 확인: `uv run --no-project --with-editable '.[dev]' pytest -q tests/test_forecasts.py`

**Checkpoint**: US1 단독으로 API가 실제 판정을 준다.

---

## Phase 4: User Story 2 - 예측이 없거나 늦으면 가짜 값 대신 상태가 보인다 (P1)

**Goal**: 판정이 없으면 빈 목록, 같은 회차면 재사용. 화면은 준비 중·지연 상태를 보인다.

**Independent Test**: 빈 결과·캐시 시험 + v3에서 API 막힘·`as_of` 2시간 전 응답으로 상태 문구 확인(SC-002, SC-005).

### Tests

- [X] T016 [P] [US2] `tests/test_forecasts.py`: 판정이 하나도 없으면 200 + `{"as_of": null, "generated_at": null, "rules_version": null, "forecasts": []}` (조회는 LATEST 하나만 실행됨)
- [X] T017 [P] [US2] `tests/test_forecasts.py`: 캐시 시험 — 같은 최신 시각으로 두 번 부르면 DECISION 조회가 1번만 실행되고, 최신 시각이 바뀌면 다시 실행된다(`test_dashboard.py::test_day_is_cached_while_latest_slot_is_the_same`과 같은 방식)

### Implementation

- [X] T018 [US2] `services/dashboard-api/app/forecasts.py`: 판정 없음 분기(T016)와 캐시 열쇠 `(("nox", t1), ("sox", t2))` 확인, 시험 통과
- [X] T019 [US2] (사람·AI Studio) v3 연결 프롬프트 작성: `E:\Downloads\v3-forecast-api-connect-prompt.md` — quickstart §4 요점 전부(운영 호출·묶음 형식 `types.ts`에 추가, 실패·빈 결과 "AI 예측 준비 중" 샘플 금지, `지금 − as_of > 90분` "AI 예측 지연 · 기준 HH:MM", `history_ratio`는 `/api/day` 같은 화면 키 6칸 비율, SOx 예상 비율 같은 모양 + "참고값(판정에 쓰지 않음)", 근거 한글 이름표 `featureLabels.ts`·방향만, 시험 추가, 건드리지 않을 파일). AI가 파일을 쓰고, 넣기·push는 사람

**Checkpoint**: US1 + US2 = 운영 배포 가능한 최소 단위.

---

## Phase 5: User Story 3 - 직전 예측이 맞았는지 보여 준다 (P2)

**Goal**: 각 예측에 60분 전 예측의 결과(맞춤·놓침·헛경보·채점 불가)와 실제 최고 비율.

**Independent Test**: 판정표 시험 + 운영에서 현황판(020) 같은 시각 채점과 대조.

### Tests

- [X] T020 [P] [US3] `tests/test_forecasts.py`: `outcome_of(entry_pred, actual_entry, actual_max)` 판정표 시험 — data-model.md 표 그대로: (1,true)→맞춤, (0,false)→맞춤, (0,true)→놓침, (1,false)→헛경보, (0|1,null)→채점 불가; 분류 예측 행 없음 → `None`. `entry_pred`는 정수 1만 참("1"·1.0·true는 거짓, 019 계약)
- [X] T021 [P] [US3] `tests/test_forecasts.py`: `build_forecasts`에 outcomes가 들어가면 같은 `(stack_key, item)` 행의 `last_outcome`에 `{predicted_entry, actual_max_ratio, result}`가 붙고, 60분 전 판정이 없는 행은 null

### Implementation

- [X] T022 [US3] `services/dashboard-api/app/forecasts.py`에 `OUTCOME_SQL` 추가: `ml.v_decision_outcome o LEFT JOIN ml.prediction p ON p.measured_at = o.measured_at AND p.stack_key = o.stack_key AND p.item = o.item AND p.slot = o.item || '_clf' WHERE (o.item, o.measured_at) IN (unnest 물질별 최신 − 60분)` → `stack_key, item, (p."values"->>'entry_pred_60m'), p.stack_key IS NOT NULL, actual_entry_60m, actual_max_ratio_60m`
- [X] T023 [US3] `services/dashboard-api/app/forecasts.py`에 `outcome_of` 구현(정수 1 판정: JSON 문자열 `"1"`을 받으면 `int`로 바꾸되 소수·불리언 표기는 거짓), `make()`에서 OUTCOME 조회 → outcomes 사전 → `build_forecasts`에 전달. T020·T021 통과

**Checkpoint**: 세 이야기 모두 API에서 완료.

---

## Phase 6: Polish & 확인

- [X] T024 전체 시험·린트: `uv run --no-project --with-editable '.[dev]' pytest -q`(T001 기준선 + 새 시험 모두 통과, SC-006), `uv run --no-project --with ruff ruff check app tests`
- [X] T025 [P] `services/dashboard-api/README.md`에 `GET /api/forecasts/latest` 한 줄(담당 A, 계약 링크) 추가. `AGENTS.md`의 `dashboard-{api,agent}` 줄에 "`app/forecasts.py`는 A(021)" 덧붙임
- [X] T026 [P] 로컬 크기 추정: 가짜 4,000행으로 `build_forecasts` 결과 JSON을 gzip해 크기를 재서 research.md R2 아래에 기록(SC-004 300KB 목표 대비)
- [X] T027 (사람) 운영 DB에서 quickstart §2 `EXPLAIN (ANALYZE)` 3개 실행 → 모두 인덱스 스캔·수십 ms인지 확인, 결과 요약을 quickstart에 기록
- [ ] T028 (사람) PR 머지 → API 배포(기존 CI) → quickstart §3: 응답 크기·첫/두 번째 요청 ms 기록(SC-003·004), 굴뚝 3곳 대조(SC-001) — 12-08 크기·시간 기록 끝(174KB, 0.22초), 대조 SQL 남음. 이때 지연 기준 오류를 찾아 `generated_at` 70분으로 바꿈
- [ ] T029 (사람) T019 프롬프트를 AI Studio에 넣기 → 변경 목록에 `.github/`·`.gitattributes`·`package.json` 없음 확인 → push·CI → v3 첫 운영 배포(수동 Run workflow) → 운영 화면에 샘플 이름·숫자 없음(SC-002), 굴뚝 3곳 화면 값 대조
- [ ] T030 (사람) D에게 공유: `ml_labels.py` 두 항목 정정(`headroom_pct` "90% 위험선까지 %p", `ratio_slope_3h` "%p/30분") — spec "정할 것"

---

## Dependencies & Execution Order

- **Setup (T001~T003)** → **Foundational (T004~T006)** → US1(T007~T015) → US2(T016~T019) → US3(T020~T023) → Polish(T024~T030)
- US2의 API 부분(T016~T018)은 US1의 라우트(T013)에 기대고, 프롬프트(T019)는 계약만 있으면 된다(US1과 병행 가능).
- US3는 US1의 `build_forecasts`(T012)에 칸 하나를 채운다. US1·US2만으로 배포해도 `last_outcome`은 null이라 화면이 그 칸을 안 그린다(계약 그대로).
- 사람 작업: T027은 PR 전이나 후 아무 때, T028은 머지 뒤, T029는 T028 뒤.

## Parallel Example

```text
US1 시험 동시 작성: T007, T008, T009, T010, T011 (같은 파일이지만 서로 다른 시험 함수 — 한 번에 써도 됨)
Polish 동시: T025 (문서), T026 (크기 추정)
```

## Implementation Strategy

1. **MVP = US1 + US2(API)**: T001~T018 → 커밋 → PR 가능 상태. 이때 `last_outcome`은 모두 null.
2. **US3**: T020~T023 → 같은 PR에 추가(작아서 나누지 않음).
3. **화면**: T019 프롬프트는 API 계약이 굳으면 바로 쓴다. 넣기는 API 운영 배포(T028) 뒤 — 그래야 운영 화면을 바로 확인할 수 있다.
4. 커밋 단위(사용자가 말할 때만): ① docs: spec·plan·tasks ② feat: forecasts 라우트 + 시험(US1·US2) ③ feat: 직전 채점(US3) ④ docs: README·AGENTS·측정값.

## Notes

- T001 기준선(2026-12-08): 49 passed, 2 skipped. 구현 뒤: **73 passed, 2 skipped**(새 시험 24개), ruff 통과.
- T026 크기(로컬, 4,000행·근거 12,000, 값은 난수): 원본 약 3MB, gzip 538KB(소수 그대로) → 비율 2자리·확률 4자리 반올림 뒤 **218KB**. 계약 약속 7에 반올림 규칙 추가.
- T019 프롬프트: `E:\Downloads\v3-forecast-api-connect-prompt.md` (5분마다 다시 불러오기, `fillHistory`, `isForecastStale`, "준비 중" → "예측 없음" 문구 포함).
- 동시 계산 잠금(12-08 추가): `_build_lock`으로 계산은 한 번에 하나. 잠금 없이 8개 동시 요청 → 무거운 조회 8번, 잠금 뒤 1번(`test_concurrent_requests_build_once`). 기다리는 요청도 DB 연결(풀 최대 5)을 잡고 있다는 점은 같으므로 잠금이 연결 사용을 늘리지 않는다. 시험 74 passed.
- 구현 중 바꾼 것: 라우트 조회 SQL은 tasks 초안과 같고, `outcome_of`는 JSON 문자열 `"1"`만 참(`"1.0"`·`"true"`·불리언은 거짓, 019 계약).
