# Tasks: 추론 파이프라인 틀

**Input**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/inference-endpoint.md](contracts/inference-endpoint.md), [quickstart.md](quickstart.md)

**Tests**: Lambda 규칙은 pytest(가짜 S3·가짜 엔드포인트 응답·규칙 파일)로 시험한다. 실제 AWS 확인은 사람이 quickstart대로 한다. 추론 로직(`inference.py`)은 만들지 않는다(FR-013).

"사람:"으로 시작하는 작업은 사용자가 직접 한다(merge·plan·apply·migrate·AWS 실행). 2026-11-30 개정(판정 단계·결과 버킷)으로 작업을 다시 묶었다. 완료 표시는 개정 내용까지 반영한 상태 기준이다.

## Phase 1: Setup

- [X] T001 사람: `origin/main`(PR #61 머지 포함)을 99 브랜치에 merge
- [X] T002 [P] `services/tms-inference/` 만들기: `README.md`, `pyproject.toml`(경로 `src/`·`dashboard-load`·`tms-silver`), `tests/conftest.py`(가짜 S3)
- [X] T003 [P] `infra/stacks/tms-inference/` 뼈대: `backend.tf`, `versions.tf`, `variables.tf`
- [X] T004 [P] `AGENTS.md` 저장소 구조, `.github/CODEOWNERS`(스택 A, 서비스 A·E)

## Phase 2: Foundational

- [X] T005 `src/smokestack_guard/silver/ml_ready_inference.py`: `LABEL_COLUMNS`에 `partial_history_usable` (research R10), #61 시험 5개 통과
- [X] T006 [P] `services/dashboard-load/migrations/009_ml.sql`: 스키마 `ml`, `ml.run`·`ml.decision`·`ml.prediction`·`ml.explanation`·`ml.alert_sent`, 뷰 `ml.v_decision_outcome`, 계정 `tms_inference`(data-model §4)
- [X] T007 [P] `services/tms-inference/common.py`: S3 JSON(gzip), `run_id`, 결과 버킷 경로(`gold/…/dt=`), 요약 로그, 단계 순서
- [X] T008 `infra/stacks/tms-inference/main.tf`: 공통 data, Lambda 5개 zip·역할·정책(plan IAM 표)·로그 그룹·함수
- [X] T009 `infra/stacks/tms-inference/storage.tf`: 결과 버킷(퍼블릭 차단, 버전 관리, SSE-S3, `gold/features/` 90일 삭제, 이전 버전 30일 삭제)
- [X] T010 `services/tms-inference/rules.json` v0(data-model §3: 상태 이상·데이터 부족 → 판단 보류, 현재 값 100·90·80·70, 정상)

## Phase 3: User Story 1 — 모델 없이도 흐름이 끝까지 돌고 판정이 남는다 (P1) 🎯 MVP

**Independent Test**: quickstart §2·§3 — plan에 SageMaker 0개, 수동 실행 성공, 판정 행 수 = 판정 대상 수, `ml.run.result = skipped_no_model`.

- [X] T011 [P] [US1] `tests/test_precheck.py`: 수집 상태가 더 새로우면 진행, 같거나 오래되면 `has_new=false`, 추론 상태 없으면 진행, `force`면 진행
- [X] T012 [US1] `precheck.py` (research R2)
- [X] T013 [P] [US1] `tests/test_invoke.py`: 활성 슬롯 없음 → `skipped_no_model`, 피처 파일 읽지 않음
- [X] T014 [US1] `invoke.py`: `SLOTS` 해석, 비면 건너뜀(호출 경로는 US4)
- [X] T015 [P] [US1] `tests/test_save.py`: 판정 파일 → `ml.run`·`ml.decision` UPSERT SQL·인자, 같은 run 두 번 → 같은 키, RDS 쓰기는 가짜 연결
- [X] T016 [US1] `save.py`: IAM 인증 접속(012 `db.connect`), `ml.run`·`ml.decision` UPSERT
- [X] T017 [US1] `state_machine.tf`: Precheck → Features → Invoke → Decide → CheckDb → Save → NotifyStage → Commit, 실패 → NotifyFailure, 단계 변경 SNS `tms-inference-stage` + `alert_email` 구독, 예약 `cron(20,50 * * * ? *)` Asia/Seoul `DISABLED` 기본, 상태 머신·예약 역할, 실행 실패 알람 → 운영 SNS; `outputs.tf`(상태 머신 ARN, 결과 버킷, 단계 토픽, 활성 엔드포인트)
- [X] T018 [US1] `terraform fmt -recursive`·`validate`
- [X] T019 사람: quickstart §1 `migrate` → §2 plan(SageMaker 0개)·apply
- [X] T020 사람: quickstart §3 수동 실행 `{"force": true}` 2회 + `force` 없이 1회 → SC-001·SC-002·SC-006·SC-007

## Phase 4: User Story 2 — 피처가 학습과 같은 규칙으로 계산된다 (P1)

**Independent Test**: quickstart §5 (SC-003).

- [X] T021 [P] [US2] `tests/test_features.py`: 가짜 Bronze 스냅샷(`_SUCCESS` 있음/없음, 8칸) → 판정 대상 = `as_of` Silver 행(nox·sox, `not_monitored` 제외), 6칸 미만은 `inference_eligible=false`로 **남음**, 상태 이상 행은 `features=null`·`status` 유지, `stack_key = 지역|사업장|굴뚝번호`, 빈 원본 → 0행·성공, NaN → null
- [X] T022 [US2] `features.py`: `load.read_recent` → Silver `as_of` 행 + `to_inference_features` 왼쪽 결합 → `gold/features/dt=…/<run_id>.json.gz`
- [X] T023 [US2] `README.md`: 피처 대조 Athena 쿼리
- [X] T024 사람: 규칙 레이어 갱신(`tms-silver` apply, #61·T005 포함) → `tms-inference` apply → 수동 실행 → 피처 대조(SC-003). 2026-11-30 결과: 11-27 14:30 칸(공백 전)을 피처 코드로 계산(로컬, 읽기만)해 `tms_silver2.ktms_ml_ready`와 비교 — 추론 가능 2,166행 = `feature_valid` 2,166행(목록 동일), 공통 3,031행 × 22칸 = 66,682칸 **차이 0**. 행 수 차이(4,084 vs 3,031)는 판단 보류용 상태 이상·끊김 행

## Phase 5: User Story 3 — 최종 판정은 규칙으로, 이유가 남는다 (P1)

**Independent Test**: 시험 입력(104%, 6칸 부족, 상태 이상, 확률 높음·낮음, 모델 없음)과 규칙 파일 → 단계·규칙 이름. 임계값만 바꾸면 해당 행만 바뀜(SC-008).

- [X] T025 [P] [US3] `tests/test_decide.py`: 위 경우별 판정, 위에서부터 처음 맞는 규칙, 빈 `when`은 항상 맞음, 확률·예측값 조건은 결과 없으면 안 맞음, 알 수 없는 조건 칸·단계 → 실패, 응답의 판정 칸(`pred_level_60m` 등)은 무시, 판정 행 수 = 대상 행 수, 규칙·모델 버전 기록, 슬롯 실패여도 판정 진행
- [X] T026 [US3] `decide.py`: 판정 대상 + 슬롯 응답(항목별 분류 확률·회귀 예측값) 결합 → 규칙 적용 → `gold/decisions/…`, 반환 `{decisions_uri, rules_version, stage_counts}` (research R11)

## Phase 6: User Story 4 — 모델과 추론 코드를 설정 값만으로 붙이고 뺀다 (P1)

**Independent Test**: 코드 비움 → plan 0개. `-var`로 코드 + 슬롯 1개 → 모델·설정·엔드포인트·로그 그룹 각 1개(apply는 하지 않음).

- [X] T027 [US4] `sagemaker.tf`: 실행 역할(슬롯 모델 경로·결과 `code/*` 읽기, ECR, 엔드포인트 로그), 활성 슬롯별 `aws_sagemaker_model`(`SAGEMAKER_SUBMIT_DIRECTORY`·`SAGEMAKER_PROGRAM`), 서버리스 설정(이름 해시, `create_before_destroy`), 엔드포인트 `tms-inference-<슬롯>`, 로그 그룹 14일
- [X] T028 [P] [US4] `tests/test_invoke.py`(추가): 슬롯 항목·`inference_eligible` 행만, 500행씩, 요청이 계약 §2 모양, 응답 행 수 다르면 그 슬롯 `failed`·다른 슬롯 계속, 일시 오류 3회 재시도, 응답 원문 `gold/predictions/…/<slot>.json`
- [X] T029 [US4] `invoke.py`: 호출 경로(계약 §2·§3)
- [X] T030 [US4] 저장 확장: `save.py`가 `ml.prediction`(응답 행 → `values`)·`ml.explanation` UPSERT, `tests/test_save.py` 추가
- [X] T031 [US4] fmt·validate, 코드 비움 plan(0개, Lambda 2개 코드만 → apply 2026-11-30)과 슬롯 1개 plan(`-var-file`: 역할·정책·로그 그룹·모델·서버리스 설정·엔드포인트 6개 + SLOTS·CODE_URI 환경 변수, apply 안 함)

## Phase 7: User Story 5 — 로그와 실행 결과를 로그 검색에서 본다 (P2)

- [X] T032 [US5] `infra/stacks/tms-log-search/variables.tf`: `pipeline_log_groups`에 `/aws/lambda/tms-inference-{precheck,features,invoke,decide,save}`, `state_machines`에 `tms-inference`
- [X] T033 사람: `tms-log-search` plan·apply → 수동 실행 → Dashboards 확인 (2026-11-30 추론 로그 25건 색인 확인, 저장 로그 1건은 `json.changed` 형 충돌로 거부 → T033b)
- [ ] T033b [US5] 저장 로그 칸 `changed` → `n_changed` (수집기 로그의 참·거짓 `json.changed`와 형 충돌), `services/log-search/dashboards/inference.ndjson` "추론 판정" 대시보드(패널 9개) → 사람: apply·수동 실행 뒤 Import

## Phase 8: User Story 6 — 단계가 오른 굴뚝만 알림 (P2)

- [X] T034 [P] [US6] `tests/test_save.py`(추가): 직전 기준 시각 대비 상승만 `changed`, 판단 보류는 비교 안 함, 첫 판정 알림 없음, 같은 실행 두 번 → 두 번째 `changed = []`(`ml.alert_sent` ON CONFLICT)
- [X] T035 [US6] `save.py`: 단계 비교·`ml.alert_sent`(data-model §5)
- [X] T036 [US6] `state_machine.tf`: `NotifyStage` 메시지(굴뚝·항목·이전→이번 단계·규칙·기준 시각)

## Phase 9: User Story 7 — 예측이 맞았는지 확인 (P3)

- [ ] T037 [US7] 사람: 판정이 쌓인 뒤 `ml.v_decision_outcome`에서 60분 뒤 실제 칸이 채워지는지 확인(뷰는 T006에 포함)

## Phase 9b: E 추론 코드 연결 (PR #100, 2026-12-01)

- [X] T043 [US4] `invoke.py`를 #100 형식으로: 요청 `rows`만·`as_of`(+09:00)·`feature_valid`·`inference_eligible`, 분류 슬롯은 비율 < 90, 응답은 행별 `model_id`·`as_of` → `measured_at`. `tests/test_invoke.py`
- [X] T044 [US4] SOx 분류 부분 이력: `features.py`가 `history` 6칸 증빙(E 검사 통과 모양일 때만), `invoke.py`가 `sox_clf`에 따로 묶어 보냄(실패해도 완전 이력 결과 유지), `rules.json` v1(`insufficient_history`에 `has_model: false`). 시험 추가
- [X] T045 [US4] 마이그레이션 `010_ml_shap.sql`(`ml.prediction` SHAP·이력 칸 5개, `ml.explanation.value_unit`), `save.py`가 `shap.top3`·메타를 저장
- [X] T046 [US4] `tests/test_e100_integration.py`: E 코드 + 실제 모델 4개 + 실제 피처로 invoke → decide → save 변환 (11-27 14:30, 12-01 09:30 칸 통과, SOx 부분 이력 109행 E 검사 통과)
- [X] T047 사람: `migrate`(010) → `tms-inference` plan·apply(Lambda 코드) → 수동 실행으로 변화 없음 확인(슬롯 비어 있음, 12-01 09:30 칸 `cc63da7f`)
- [X] T048 같이: E 코드(#100 `52622b6`)를 `code/v1/sourcedir.tar.gz`(requirements xgboost만)로 올림 → 슬롯 `sox_clf` = S3-C(부분 이력까지 시험) → AWS 이미지는 켜질 때 설치 불가로 실패 → xgboost를 넣은 ECR 이미지(`serving-image/`, `ecr.tf`)로 교체 → 직접 호출(콜드 스타트 22초) → 수동 실행 `45f22617`로 `ml.prediction` 725행·SHAP 저장, 채점 뷰 확인 (research R16)
- [ ] T049 #100 리뷰 댓글(사용자 말투 초안, 승인 뒤 게시)
- [X] T050 (2026-12-04, Map 대신 invoke Lambda 안의 스레드 병렬로 대체 — 슬롯별 실패 분리는 그대로, 상태 머신 변경 없음. 6슬롯이 가장 느린 콜드 스타트 하나만 기다림) 원안: 슬롯 4개를 채울 때 호출을 Step Functions Map(슬롯별 병렬)으로: invoke Lambda는 슬롯 하나만 처리, 슬롯별 재시도·시간 제한, 결과를 모아 decide에 넘김. 2026-12-01 측정 콜드 스타트 약 22초(6분 유휴 뒤) → 순차 4개면 약 90초, 병렬이면 가장 느린 것 하나
- [ ] T051 화면용 굴뚝별 최신 예측 뷰(마이그레이션 011): 현재 비율·단계·진입 확률·임계·예상 비율·이력 6칸·SHAP 상위 3·직전 예측 채점. D의 UI 데이터 형태(StackForecast)에 맞춤. 예측이 없으면 null이라 슬롯을 채우면 화면 수정 없이 값이 나타난다
- [ ] T052 #100 머지 뒤: 손으로 올린 `code/v1/` 대신 Terraform이 `services/ml-inference/`를 묶어 `code/<내용 해시>/`에 올리고 `inference_code_uri`를 자동으로 채움(requirements는 xgboost만)
- [ ] T053 RDS가 꺼져 Save를 건너뛴 회차를 S3 gold(decisions·predictions)로 다시 채우는 사람 명령(지난 run_id의 경로로 save를 다시 부름, 알림은 보내지 않음)
- [X] T054 (2026-12-04) 6슬롯: 분류 N5.2-C·S5.1-C 교체 + 회귀 4개 시험(직접 `{item}_reg` = N6.3-R·S6.3-R CatBoost, 변화량 `{item}_delta_reg` = N6.2-R·S6.2-R LightGBM, 출력 + ratio_pct). 슬롯 종류는 이름 끝말(`_clf`·`_reg`)로 정함(`common.slot_kind`). 판정 행의 `pred_ratio_60m`은 직접 회귀만, 변화량은 `ml.prediction`·채점에만. 추론 코드 v3(LightGBM·`prediction_transform`·`sox-partial-v2`), 이미지 `…-lgbm-4.6.0`. 마이그레이션 013: `ml.prediction.slot` CHECK 6개 + `v_ops_model_score` 회귀 칸(RMSE·편향·기준선·회귀 진입 채점), 현황판 E 탭 회귀 표

## Phase 10: Polish

- [ ] T038 [P] `README.md`: 흐름, 규칙 파일 바꾸는 법(PR, E 리뷰), 슬롯·코드 채우는 법, 되돌리기, 로그 칸
- [ ] T039 [P] E에게 보낼 안내 초안: 계약 요약(숫자만 반환, 판정은 `rules.json`), 확인 3가지 — 사용자 확인 뒤 전달
- [ ] T040 [P] D에게 보낼 안내 초안: `ml.decision`·`ml.v_decision_outcome` 읽기, 단계 6개(판단 보류 포함) 화면 표시 — 사용자 확인 뒤 전달
- [ ] T041 [P] PR #61 후속 댓글 초안(R10 수정 알림) — 사용자 승인 뒤 게시
- [ ] T042 전체 pytest, `terraform fmt -recursive`·`validate`, tasks 체크 갱신

## Dependencies

- Phase 1·2 → 나머지
- US1(T011~T020)은 T021~T022(피처)·T025~T026(판정) 코드가 있어야 수동 실행이 끝까지 간다 → 구현 순서는 T011~T016 → T021~T022 → T025~T026 → T017~T020
- US4(T027~T031)는 US1 뒤. US5(T032·T033)는 T019 뒤. US6(T034~T036)은 T016·T017 뒤. US7은 판정이 쌓인 뒤
- 후속(범위 밖): 추론 코드·모델 규칙 도착 → quickstart §6

## Implementation Strategy

1. MVP = Phase 1~5(US1·US2·US3): 모델 없이 흐름이 돌고, 모든 굴뚝·항목에 기본 규칙 판정(현재 값 구간·판단 보류)이 이유와 함께 남는다.
2. US4로 슬롯 구조와 실제 호출 경로 → US5 로그 → US6 알림 → US7 확인.
3. 커밋은 Phase 단위(계획을 먼저 보여 줌). apply·migrate·실행은 사람.
