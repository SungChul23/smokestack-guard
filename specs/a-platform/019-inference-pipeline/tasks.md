# Tasks: 추론 파이프라인 틀

**Input**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/inference-endpoint.md](contracts/inference-endpoint.md), [quickstart.md](quickstart.md)

**Tests**: Lambda 규칙은 pytest(가짜 S3·가짜 엔드포인트 응답)로 시험한다. 실제 AWS 확인은 사람이 quickstart대로 한다. 추론 로직(`inference.py`)은 만들지 않는다(FR-013).

"사람:"으로 시작하는 작업은 사용자가 직접 한다(브랜치·merge·plan·apply·migrate·AWS 실행).

## Phase 1: Setup

- [ ] T001 사람: `origin/main`(PR #61 머지 포함)을 99 브랜치에 merge → `src/smokestack_guard/silver/ml_ready_inference.py`가 브랜치에 생김
- [ ] T002 [P] `services/tms-inference/` 만들기: `README.md`(역할·흐름·시험 방법), `tests/__init__.py`, 시험 실행 설정(`pyproject.toml`, `src/`·`services/dashboard-load`·`services/tms-silver`를 경로에)
- [ ] T003 [P] `infra/stacks/tms-inference/` 뼈대: `backend.tf`(key `stacks/tms-inference/terraform.tfstate`), `versions.tf`(default_tags `stack = "tms-inference"`), `variables.tf`(raw_bucket_name, serving_bucket_name, pandas_layer_arn, rules_layer_name, alert_topic_name, db_instance_identifier, feature_hours=4, model_slots = {nox_clf, sox_clf, nox_reg, sox_reg} 기본 "", inference_code_uri 기본 "", sklearn_image_uri, serverless_memory_mb=2048, serverless_max_concurrency=1, schedule_enabled=false), `outputs.tf`
- [ ] T004 [P] `AGENTS.md` 저장소 구조에 `tms-inference` 스택·`services/tms-inference/` 한 줄씩, `.github/CODEOWNERS`에 두 경로(A)

## Phase 2: Foundational (모든 이야기의 선행)

- [ ] T005 `src/smokestack_guard/silver/ml_ready_inference.py`: `LABEL_COLUMNS`에 `partial_history_usable` 추가(research R10). `tests/test_ml_ready_inference.py` 5개 통과 확인. 빈칸 행 추론 여부 규칙은 바꾸지 않는다(E·C 결정)
- [ ] T006 [P] `services/dashboard-load/migrations/009_ml.sql`: 스키마 `ml`, 표 `ml.run`·`ml.prediction`(PK `measured_at, stack_key, item, slot`)·`ml.explanation`(PK `… , rank`)·`ml.alert_sent`(PK `stack_key, item, measured_at`), 계정 `tms_inference`(rds_iam, `ml` 읽기·쓰기, `ref` 읽기), `tms_app`에 `ml` 읽기 (data-model §3)
- [ ] T007 [P] `services/tms-inference/common.py`: S3 JSON·parquet 읽고 쓰기, `run_id`(`<as_of YYYYMMDDTHHMM>-<실행 이름 앞 8자>`), 요약 한 줄 JSON 로그(원문·피처 값 금지, FR-019), 단계 순서 `정상<주의<경고<위험<초과`
- [ ] T008 `infra/stacks/tms-inference/main.tf`: 공통 data(caller, 원본·serving 버킷, 운영 SNS, VPC·app 서브넷·`tms-loader` 보안그룹, 규칙 레이어 최신, pg8000 레이어), Lambda 4개 코드 zip, 역할·인라인 정책(plan IAM 표), 로그 그룹 14일, 함수 4개(precheck 256MB/30s, features 3072MB/300s, invoke 512MB/300s, save 512MB/120s VPC)

## Phase 3: User Story 1 — 모델 없이도 흐름이 끝까지 돈다 (P1) 🎯 MVP

**Goal**: 모델·코드를 비운 채 수동 실행이 확인 → 피처 → 호출 건너뜀 → 실행 기록 → 상태 기록까지 성공.

**Independent Test**: quickstart §2·§3 — plan에 SageMaker 0개, 수동 실행 성공, `ml.run` 1행 `skipped_no_model`.

- [ ] T009 [P] [US1] `services/tms-inference/tests/test_precheck.py`: 수집 상태가 더 새로우면 진행, 같거나 오래되면 `has_new=false`, 추론 상태 파일 없으면 진행, `force`면 항상 진행
- [ ] T010 [US1] `services/tms-inference/precheck.py`: `tms_cleansys/_state/latest.json`의 `last_changed_at` vs `serving/state/latest.json`의 `source_changed_at` (research R2)
- [ ] T011 [P] [US1] `services/tms-inference/tests/test_invoke.py`: 활성 슬롯 없음 → `result = skipped_no_model`, 피처 파일 읽지 않음
- [ ] T012 [US1] `services/tms-inference/invoke.py`: 환경 변수 `SLOTS`(활성 슬롯만) 해석, 비어 있으면 건너뜀 반환(호출 경로는 US3)
- [ ] T013 [P] [US1] `services/tms-inference/tests/test_save.py`: 결과 없음 → `ml.run` 한 행만 쓰고 `changed = []`; 같은 run_id 두 번 → 한 행
- [ ] T014 [US1] `services/tms-inference/save.py`: IAM 인증 접속(012 `db.py` 방식), `ml.run` UPSERT, `changed` 반환(결과 저장은 US5)
- [ ] T015 [US1] `infra/stacks/tms-inference/state_machine.tf`: 상태 머신(plan 흐름: Precheck → Features → Invoke → CheckDb → Save → NotifyStage → Commit, 실패 → NotifyFailure), Commit은 `aws-sdk:s3:putObject`로 `serving/state/latest.json`, 단계 변경 SNS 토픽 `tms-inference-stage`, 상태 머신 역할, 예약 `cron(20,50 * * * ? *)` Asia/Seoul `DISABLED` 기본, 예약 역할, 실행 실패 알람 → 운영 SNS
- [ ] T016 [US1] `terraform fmt -recursive`·`validate`(WSL `/mnt/c/terraform/terraform.exe`)
- [ ] T017 사람: quickstart §1 `migrate`(009) → §2 `tms-inference` plan(SageMaker 0개 확인)·apply
- [ ] T018 사람: quickstart §3 수동 실행 `{"force": true}` 2회 + `force` 없이 1회 → SC-001·SC-002·SC-006 확인

## Phase 4: User Story 2 — 피처가 학습과 같은 규칙으로 계산된다 (P1)

**Goal**: Bronze 4시간 → `to_silver` → `to_inference_features`, 결과 파일과 대상·제외 수.

**Independent Test**: quickstart §5 — 같은 기준 시각의 피처 22개가 `tms_silver2.ktms_ml_ready`와 굴뚝 10개 이상 같다(SC-003).

- [ ] T019 [P] [US2] `services/tms-inference/tests/test_features.py`: 가짜 Bronze 스냅샷(`_SUCCESS` 있음/없음 섞음, 8칸) → 굴뚝·항목당 1행, `stack_code = 지역|사업장|굴뚝번호`, 6칸 미만 굴뚝은 `inference_eligible=false`로 제외 수에 셈, 빈 원본 → 0행·성공
- [ ] T020 [US2] `services/tms-inference/features.py`: `load.read_recent(bucket, now, FEATURE_HOURS, s3)` → `to_inference_features(silver, data_source="ktms")` → `serving/runs/<run_id>/features.parquet`·`features.json`, 반환 `{run_id, as_of, features_uri, n_stacks, n_eligible, n_excluded}`
- [ ] T021 [US2] `infra/stacks/tms-inference/main.tf`: features zip에 `services/dashboard-load/load.py`·`services/tms-silver/ktms_pipeline.py` 포함, 레이어 pandas + 규칙(PR #61 포함 버전)
- [ ] T022 [US2] `services/tms-inference/README.md`: 피처 대조 Athena 쿼리(`features.parquet`를 내려받아 비교하거나 `ktms_ml_ready`에서 같은 `measured_at`·`stack_code` 22칸 조회)
- [ ] T023 사람: C 규칙 레이어 갱신(`tms-silver` apply, #61·T005 포함) 뒤 `tms-inference` apply → 수동 실행 → quickstart §5 대조(SC-003)

## Phase 5: User Story 3 — 모델과 추론 코드를 설정 값만으로 붙이고 뺀다 (P1)

**Goal**: 코드·슬롯이 채워진 것만 SageMaker 자원이 생기고, 호출 Lambda가 그 엔드포인트만 부른다.

**Independent Test**: 코드 비움 → plan 0개. 코드 + 슬롯 1개(시험용 가짜 경로)를 `-var`로 주고 plan → 모델·설정·엔드포인트·로그 그룹 각 1개(apply는 하지 않음, 추론 코드 없음).

- [ ] T024 [US3] `infra/stacks/tms-inference/sagemaker.tf`: `local.active_slots`, 실행 역할 `tms-sagemaker-inference`(슬롯 모델 경로·`serving/code/*` 읽기, ECR 받기, 엔드포인트 로그), `aws_sagemaker_model`(이미지 `sklearn_image_uri`, `SAGEMAKER_SUBMIT_DIRECTORY`·`SAGEMAKER_PROGRAM=inference.py`), `aws_sagemaker_endpoint_configuration`(serverless, 이름에 내용 해시, `create_before_destroy`), `aws_sagemaker_endpoint` `tms-inference-<슬롯>`, 로그 그룹 `/aws/sagemaker/Endpoints/<이름>` 14일
- [ ] T025 [US3] `infra/stacks/tms-inference/main.tf`: invoke 함수 환경 변수 `SLOTS`(활성 슬롯 → item·endpoint), 역할에 `sagemaker:InvokeEndpoint` on `endpoint/tms-inference-*`
- [ ] T026 [P] [US3] `services/tms-inference/tests/test_invoke.py`(추가): 슬롯 항목 행만·`inference_eligible`만 보냄, 500행씩 나눔, 요청 본문이 계약 §2 모양(이름 붙은 22개, 없는 값 `null`), 응답 행 수 다르면 그 슬롯 `failed`·다른 슬롯 계속, 일시 오류 3회 재시도, 응답 원문을 `predictions/<slot>.json`에 보관
- [ ] T027 [US3] `services/tms-inference/invoke.py`: 위 호출 경로(계약 [inference-endpoint.md](contracts/inference-endpoint.md) §2·§3), 결과 `invoke.json`, 반환 `{run_id, slots, result}`
- [ ] T028 [P] [US3] `infra/stacks/tms-inference/storage.tf`: serving 버킷 `serving/runs/` 30일 수명 주기 — 버킷에 기존 수명 주기 규칙이 있는지 먼저 조회하고(덮어쓰기 위험), 있으면 Lambda가 오래된 실행을 지우는 대신 규칙을 합치는 방법을 plan에 적는다
- [ ] T029 [US3] fmt·validate, 코드 비움 plan(0개)과 `-var` 슬롯 1개 plan(4종 각 1개) 확인 기록

## Phase 6: User Story 4 — 로그와 실행 결과를 로그 검색에서 본다 (P2)

**Independent Test**: 수동 실행 5분 뒤 Dashboards에서 `tms-inference-*` 로그와 실행 결과 1건, 일부러 실패시키면 운영 알림(SC-005).

- [ ] T030 [US4] `infra/stacks/tms-log-search/variables.tf`: `pipeline_log_groups`에 `/aws/lambda/tms-inference-precheck`·`-features`·`-invoke`·`-save`, `state_machines`에 `tms-inference`
- [ ] T031 사람: `tms-log-search` plan(구독 필터 4 추가, 규칙 패턴 변경)·apply → 수동 실행 → Dashboards 확인, 존재하지 않는 run 입력 등으로 실패 1회 → 운영 메일 확인

## Phase 7: User Story 5 — 단계가 바뀐 굴뚝만 알림 (P3)

**Independent Test**: 가짜 결과 두 벌(이전·이번, 한 굴뚝만 단계 상승)을 저장 → 알림 대상 1개, 같은 것 다시 저장 → 0개.

- [ ] T032 [P] [US5] `services/tms-inference/tests/test_save.py`(추가): 응답 → `ml.prediction` UPSERT(`stage`, 나머지 칸 `values`), `explanation` 목록 → `ml.explanation` 순서대로, 직전 기준 시각 대비 단계 상승만 `changed`, 같은 실행 두 번 → 두 번째 `changed = []`(`ml.alert_sent` ON CONFLICT), 단계 없음 → 판정 안 함
- [ ] T033 [US5] `services/tms-inference/save.py`: 위 저장·판정(data-model §4)
- [ ] T034 [US5] `infra/stacks/tms-inference/state_machine.tf`: `NotifyStage` 메시지(굴뚝 키·항목·이전→이번 단계·기준 시각), `changed[0]` 있을 때만

## Phase 8: Polish

- [ ] T035 [P] `services/tms-inference/README.md`: 흐름 그림, 슬롯·코드 채우는 법(quickstart §6), 되돌리기, 로그 필드
- [ ] T036 [P] E에게 보낼 안내 초안: 계약 [inference-endpoint.md](contracts/inference-endpoint.md) 요약(①②③ 결정, 부분 이력 질문) — 사용자 확인 뒤 전달
- [ ] T037 [P] PR #61 후속 댓글 초안: `partial_history_usable` 시험 실패와 T005 수정, 부분 이력 질문 — 사용자 승인 뒤 게시
- [ ] T038 전체 pytest, `terraform fmt -recursive`·`validate`, tasks 체크 갱신

## Dependencies

- T001 → T005, T019~T021 (#61 코드가 브랜치에 있어야 함)
- T002·T003 → 나머지. T006·T007 → T013·T014·T032
- T008 → T015 → T016 → T017 → T018 (US1 완료)
- US2(T019~T023)는 T008 이후 언제든. T023은 T005가 규칙 레이어에 들어간 뒤
- US3(T024~T029)는 T008·T012 이후. US4(T030·T031)는 T017 이후. US5(T032~T034)는 T014·T015 이후
- 후속(범위 밖): 추론 코드 도착 → quickstart §6

## Parallel Example

```text
T002, T003, T004 동시
T005, T006, T007 동시
테스트 T009, T011, T013 동시 → 구현 T010, T012, T014
```

## Implementation Strategy

1. MVP = Phase 1~3(US1): 모델 없이 흐름이 돌고 상태·실행 기록이 남는 것까지. 피처는 US1에서 이미 호출되므로 T019~T021을 US1과 함께 구현해도 된다(분리는 시험·확인 기준).
2. US2로 피처 정확성 확인 → US3로 슬롯 구조 → US4 로그 → US5 알림.
3. 커밋은 Phase 단위(사용자에게 계획을 먼저 보여 줌). apply·migrate·실행은 사람.
