---
description: "Task list — 대시보드에 NOx·SOx 외 물질 5종 보여 주기"
---

# Tasks: 대시보드에 NOx·SOx 외 물질 5종 보여 주기

**Input**: `specs/a-platform/023-extra-pollutants/` (spec·plan·research·data-model·contracts·quickstart)

**Tests**: 포함. API·적재 동작이 바뀌므로 바꾸기 전에 시험을 먼저 쓴다.

**사람이 하는 일**(에이전트는 실행하지 않음): `terraform apply`, 마이그레이션, Lambda 배포, backfill, RDS 측정 질의, 화면 배포.

**시험 명령**
- API: `cd services/dashboard-api && uv run --no-project --with-editable '.[dev]' pytest -q`
- 적재: `cd services/dashboard-load && pytest -q` (PostgreSQL 시험은 CI의 서비스 컨테이너에서 돈다)

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup (기준선)

- [X] T001 RDS 측정 기준선(quickstart §1)을 research R7에 기록한다. 12-09 완료: 관측 1.93GB, 전국 하루 55ms, 남은 공간 11.5GB.
- [X] T002 RDS 자동 확장 상한 50 → 100GB, `infra/stacks/tms-database/main.tf`(커밋 ea7da86). `terraform fmt` 확인을 마쳤다.
- [X] T003 기존 시험 기준선을 아래 Notes에 기록한다: `services/dashboard-api`와 `services/dashboard-load`의 전체 통과 수.

---

## Phase 2: Foundational (물질 목록 한 곳의 약속)

- [X] T004 `services/dashboard-api/app/dashboard.py`의 물질 상수를 둘로 나눈다.
  - `ITEMS: tuple[str, ...] = ("nox", "sox")`: 이름과 뜻(주 물질, 전국·판정용)을 그대로 둬서 `build_day` 기본값, `/api/decisions`가 바뀌지 않게 한다.
  - `ALL_ITEMS: tuple[str, ...] = ("nox", "sox", "tsp", "hcl", "co", "nh3", "hf")`: data-model §1 순서.
  - 위 주석의 "물질이 늘면…" 문단을 spec 023을 가리키게 고친다.
- [X] T005 [P] `services/dashboard-load/load.py`의 `ITEMS`를 `("nox", "sox", "tsp", "hcl", "co", "nh3", "hf")`로 바꾼다. 모듈 설명 "(3) NOx·SOx만 남기는 것"을 "(3) 대시보드 물질 7개만 남기는 것(spec 023)"으로 고친다.
- [X] T006 [P] 시험 `services/dashboard-load/tests/test_load.py`(없으면 기존 load 시험 파일)에 두 가지를 추가한다.
  - `load.ITEMS`가 `smokestack_guard.silver.ktms.ITEMS`와 같은 집합·순서인지
  - `dashboard-api`의 `ALL_ITEMS`와 같은 값인지. 문자열 상수 비교로 하고, API 패키지를 import하지 않는다.

**Checkpoint**: 물질 목록이 Silver·적재·API에서 같다.

---

## Phase 3: User Story 2 — NOx·SOx 관제 화면은 느려지지 않는다 (P1) 🎯 API 먼저 배포

**Goal**: 관측 표에 물질이 늘어도 `/api/day`는 NOx·SOx만 읽는다.

**Independent Test**: `/api/day` 응답이 바꾸기 전과 같다. SQL에 물질 조건이 있다.

- [X] T007 [US2] 시험 `services/dashboard-api/tests/test_dashboard.py`를 추가한다.
  - `/api/day`가 실행하는 관측 SQL에 `item = ANY(` 조건이 있고, 인자로 `['nox','sox']`를 넘기는지 확인한다(가짜 연결이 받은 SQL·인자 검사).
  - 가짜 행에 `tsp` 행이 섞여 있어도 응답 `stacks` 안에 `tsp` 키가 없어야 한다.
- [X] T008 [US2] `dashboard.py`를 수정한다.
  - `DAY_SQL`의 WHERE에 `AND m.item = ANY(%s)`를 더한다.
  - `day()`에서 `_rows(conn, DAY_SQL, (latest - STEP * SLOTS, latest, list(ITEMS)))`로 넘긴다.
  - 응답 모양은 바꾸지 않는다.
- [X] T009 [US2] T007 시험과 기존 `test_dashboard.py` 전체가 통과하는지 확인한다.

**Checkpoint**: 적재를 넓혀도 관제 화면의 질의와 응답이 같다.

---

## Phase 4: User Story 1 — 굴뚝의 다른 물질도 본다 (P1)

**Goal**: `/api/series`가 고른 물질만 주고, 그 굴뚝이 재는 물질 목록을 함께 준다(contracts/series-api.md).

**Independent Test**: `?items=tsp,hcl`이면 두 물질 칸만 온다. 인자가 없으면 지금과 같고 `measured_items` 칸만 더해진다. `items=pm10`이면 400이다.

### 시험 (먼저)

- [X] T010 [P] [US1] `services/dashboard-api/tests/test_dashboard.py`에 순수 함수 `parse_items(raw: str | None) -> tuple[str, ...]` 시험을 추가한다.
  - `None` → `("nox","sox")`
  - `"hcl,tsp"` → `("tsp","hcl")`: 고정 순서로 정렬
  - `"tsp,tsp"` → `("tsp",)`
  - `""`, `"pm10"`, `"tsp,pm10"` → `HTTPException` 400, `detail.code == "bad_item"`
- [X] T011 [P] [US1] `/api/series` 라우트 시험을 추가한다(기존 가짜 연결 방식).
  1. `items` 없음 → 관측 SQL 인자에 `['nox','sox']`가 들어가고, 응답에 `nox`·`sox` 칸과 `measured_items`가 있다.
  2. `items=tsp,hcl` → 인자 `['tsp','hcl']`, 응답에 `tsp`·`tspLimit`·`hcl`·`hclLimit`만 있고 `nox`가 없다.
  3. 고른 물질 행이 없으면 404 `no_data`. 지금과 같다.
  4. `measured_items`는 가짜 조회가 돌려준 물질을 고정 순서로 정렬한 목록이다.
  5. 같은 굴뚝이라도 물질 목록이 다르면 캐시 키가 다르다. 두 번째 요청이 첫 번째 캐시를 받지 않아야 한다.

### 구현

- [X] T012 [US1] `dashboard.py`에 `parse_items`를 추가한다.
  - 쉼표로 나누고 공백을 없앤 뒤 중복을 제거한다.
  - 하나라도 `ALL_ITEMS` 밖이거나 비면 `HTTPException(400, {"code": "bad_item", "message": f"모르는 물질: {…}"})`를 낸다.
  - `ALL_ITEMS` 순서로 정렬한 튜플을 돌려준다.
- [X] T013 [US1] `dashboard.py`의 `SERIES_SQL` WHERE에 `AND m.item = ANY(%s)`를 더한다. 기본 키 `(stack_key, item, measured_at)` 앞 두 칼럼을 쓴다(research R3).
- [X] T014 [US1] `dashboard.py`에 `MEASURED_ITEMS_SQL`을 추가한다. 물질마다 기본 키로 한 행만 확인한다(research R4).

  ```sql
  SELECT it.item FROM unnest(%s::text[]) AS it(item)
  WHERE EXISTS (SELECT 1 FROM obs.measurement_30m m
                WHERE m.stack_key = %s AND m.item = it.item
                  AND m.measured_at >= %s AND m.limit_value IS NOT NULL)
  ```

  인자는 `(list(ALL_ITEMS), db_key, latest - timedelta(days=30))`이다.
- [X] T015 [US1] `dashboard.py`의 `series()` 시그니처를 `series(stack: str, user, conn, items: str | None = None)`으로 바꾼다.
  - `chosen = parse_items(items)`
  - 조회: `_rows(conn, SERIES_SQL, (db_key, start, latest, list(chosen)))`
  - 응답: `build_day(latest, rows, keys, count, chosen)`에 `"measured_items"`를 더한다. 정렬된 목록이다.
  - 캐시 이름: `f"series:{stack}:{','.join(chosen)}"`
  - 독스트링에 `items` 인자를 한 줄 적는다.
- [X] T016 [US1] T010·T011과 `dashboard-api` 시험 전체가 통과하는지 확인하고, `ruff check`를 돌린다.

**Checkpoint**: API를 배포할 수 있다(quickstart §2). 사람이 배포하고 `/api/day`가 그대로인지 확인한다.

---

## Phase 5: User Story 3 — 용량·적재 시간을 알고 넓힌다 (P2)

**Goal**: 관측 표가 7개 물질을 받고, 적재와 backfill이 채운다.

**Independent Test**: 마이그레이션 뒤 `tsp`는 들어가고 `pm10`은 거부된다. backfill한 기간의 물질별 행 수가 Silver와 같다.

- [X] T017 [P] [US3] `services/dashboard-load/migrations/016_extra_items.sql`을 만든다.
  - 머리 주석: spec 023, 물질 7개, 기본 키·인덱스는 그대로
  - 본문:

    ```sql
    ALTER TABLE obs.measurement_30m DROP CONSTRAINT IF EXISTS measurement_30m_item_check;
    ALTER TABLE obs.measurement_30m ADD CONSTRAINT measurement_30m_item_check
      CHECK (item IN ('nox','sox','tsp','hcl','co','nh3','hf')) NOT VALID;
    ALTER TABLE obs.measurement_30m VALIDATE CONSTRAINT measurement_30m_item_check;
    ```

  - 제약 이름은 003의 이름 없는 제약에 PostgreSQL이 붙인 기본 이름이다. 구현 전에 시험 DB에서 `\d obs.measurement_30m`으로 확인한다.
- [X] T018 [P] [US3] `services/dashboard-load/tests/test_db.py`에 시험을 추가한다.
  - 마이그레이션 적용 뒤 `item='tsp'` 행은 upsert되고, `item='pm10'`은 `CheckViolation`(pg8000 예외)이 난다.
  - 기존 `test_migrations_apply_once…`의 파일 수 시험은 자동으로 16+3이 된다.
- [X] T019 [US3] `services/dashboard-load/tests/`의 `prepare_rows` 시험을 추가한다.
  - Silver 행에 7개 물질과 모르는 물질 `xx`가 섞여 있으면 7개만 남는다.
  - 값이 없는 칸은 value null + 상태 번호로 남는다. 0으로 채우지 않는다.
- [X] T020 [US3] 일일 요약 시험을 추가한다. `tsp` 행이 있는 날 `refresh_daily_summaries` 뒤 `obs.daily_stack_summary`에 `item='tsp'` 행이 생기고, `nox` 행의 값이 바뀌지 않는다.
- [X] T021 [US3] `services/dashboard-load` 시험 전체를 돌리고 `ruff check`를 돌린다.
- [X] T022 [US3] (사람) quickstart §3~§5 순서로 진행한다.
  - 마이그레이션 016 → `tms-dashboard-load` plan·apply(코드 해시만 바뀌어야 함)
  - 다음 회차 물질별 행 수 확인
  - backfill `--from 2026-10-30 --to <어제>`
  - Athena와 RDS 물질별 행 수 대조(SC-007)
- [X] T023 [US3] (사람이 측정, 에이전트가 기록) quickstart §1을 다시 돌려 전·후 크기, 전국 하루 실행 시간, 30분 적재 실행 시간(`run_dashboard_load.py status`)을 research R7 "넓힌 뒤" 표에 적는다. 전국 하루 실행 시간이 기준선의 1.5배를 넘으면 `(measured_at, item)` 인덱스 검토 작업을 추가한다. → 12-09 기록. 전국 하루 실행 계획은 다시 재지 않음(R7).

---

## Phase 6: User Story 1 (화면) — v3 물질 선택

- [ ] T024 [US1] v3 AI Studio 프롬프트를 작성한다. 이 tasks의 Notes에 붙이고 사용자에게 전달한다. 내용:
  - `/api/series?items=` 사용, `measured_items`로 선택지 만들기, 기본 NOx·SOx
  - 굴뚝 상세 팝업과 추세 분석에 물질 칩
  - 물질 이름표(data-model §1), 단위는 확인 전 비움
  - 비율 그래프·100% 기준선·"미수신" 표시를 같은 규칙으로
  - 단계 칸·경고·AI는 NOx·SOx 유지
  - `AI_STUDIO.md`·README 규칙 추가, 시험
- [ ] T025 [US1] (사람) 화면 배포 뒤 SC-001 대조를 한다. 먼지·HCl·CO·NH3·HF를 재는 굴뚝을 1곳씩 골라 화면 값 = RDS = Silver인지 확인하고, 결과를 Notes에 적는다.
- [ ] T026 [US2] (사람) SC-003 대조를 한다. 같은 시각에서 관제 요약 패널·경고 목록 숫자가 배포 전후 같은지 확인한다.

---

## Phase 7: User Story 4 — 에이전트 영향 공유 (P3)

- [ ] T027 [US4] 이슈 #132 댓글 초안을 쓴다(게시는 사용자 확인 후). 내용은 research R6 표 두 줄이다.
  - `plan_call.py:226`: `AND item IN ('nox','sox')` 제안
  - `queries.py:392`: 결과 같음

---

## Phase 8: Polish

- [X] T028 [P] `services/dashboard-api` README 또는 모듈 설명에 `/api/series?items=`와 `measured_items`를 한 줄 적는다.
- [X] T029 [P] `AGENTS.md`를 갱신한다. 저장소 구조의 `dashboard-load` 줄에 "관측 7개 물질(023)"을 적는다(필요할 때만, 짧게).
- [ ] T030 PR 본문 초안을 쓴다. spec 링크 하나, 배포 순서, D 리뷰 요청(`dashboard.py` 변경 범위 세 가지)을 넣고 `Closes #132`를 붙인다. 생성은 사용자 확인 후다.

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 → **Phase 3(US2) → Phase 4(US1 API)**: 이 둘이 같은 파일(`dashboard.py`)이라 순서대로 한다 → **API 배포** → Phase 5(US3: 마이그레이션·적재·backfill) → Phase 6(화면) → Phase 7·8
- **배포 게이트**: Phase 5의 적재 배포(T022)는 API 배포(Phase 3·4)가 운영에 나간 뒤에만 한다(spec FR-021).
- [P]: T005·T006(적재 파일)은 T004(API 파일)와 병렬로 할 수 있다. T017·T018은 서로 다른 파일이다.

## Implementation Strategy

1. **MVP = Phase 3**: 관측 표가 늘어도 관제 화면이 안전하다. 혼자 배포해도 아무것도 바뀌지 않는다.
2. Phase 4로 API를 완성하고 한 번에 배포한다.
3. Phase 5에서 데이터를 채운다. 화면은 마지막이다.

## Notes

- **T003 기준선(12-09)**: `dashboard-api` 74 통과·2 건너뜀, `dashboard-load` 17 통과·30 건너뜀(로컬에 PostgreSQL 없음).
- **구현 뒤(12-09)**: `dashboard-api` 81 통과·2 건너뜀(+7). `dashboard-load` 51 통과(PostgreSQL 16 컨테이너 `pgvector/pgvector:pg16`, CI와 같음, DB 시험 포함 +4). `ruff check` 둘 다 통과.
- T006: 물질 목록 시험은 `tests/test_load.py::test_items_match_silver_api_and_migration`(Silver·API·016 세 곳). API 쪽은 `tests/test_dashboard.py::test_all_items_match_silver_order`.
- T017: 제약 이름 `measurement_30m_item_check`는 시험 DB에서 확인(시험이 이름으로 거부를 확인).
- T019·T020: `prepare_rows`는 `test_load.py`, 일일 요약은 `test_db.py::test_daily_summary_adds_extra_items_without_changing_nox`.
- T028: `dashboard.py` 모듈 설명에 `items`·`measured_items` 적음.
