---

description: "팀 운영 현황판 (020) 작업 목록"
---

# Tasks: 팀 운영 현황판 (역할별 미션 KPI)

**Input**: `specs/a-platform/020-team-ops-dashboard/` — plan.md, spec.md, research.md, data-model.md, contracts/ops-datasets.md, quickstart.md

**Prerequisites**: #99(019)가 main에 머지되어 마이그레이션 009·010(`ml.*`)이 저장소에 있어야 011을 만들 수 있다. 이 브랜치(106)는 #99 머지 뒤 main을 반영한다.

**Tests**: plan이 뷰 시험을 정했다(로컬 PostgreSQL, `services/dashboard-load/tests`, `TEST_PG_*`). 시험을 먼저 쓰고 실패를 본 뒤 뷰를 만든다.

**누가**: "사람"이 붙은 작업은 사용자가 한다(apply·migrate·비밀번호·콘솔·초대). AI는 코드·`terraform fmt`·`validate`·`plan`(사용자 실행)까지 한다(AGENTS.md).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이고 앞 작업에 의존하지 않아 같이 할 수 있음
- **[Story]**: 사용자 이야기 (US1 모델 탭, US2 플랫폼 탭, US3 수집·계약, US4 에이전트·비용, US5 열람)

---

## Phase 1: Setup

**Purpose**: 폴더·스택 뼈대, 소유자, 계정 상태 기록

- [X] T001 사람: Quick 콘솔(계정 관리 → 구독)에서 체험 종료일을 확인하고 `specs/a-platform/020-team-ops-dashboard/research.md` R2의 "(미기록 — T001)"를 날짜로 바꾼다
- [X] T002 [P] 새 스택 뼈대 `infra/stacks/tms-ops-dashboard/backend.tf`(bucket `smokestack-tfstate-952900391026`, key `stacks/tms-ops-dashboard/terraform.tfstate`, region `ap-northeast-2`, `use_lockfile = true`, `encrypt = true`)·`versions.tf`(`required_version = "~> 1.15.0"`, aws `~> 6.0`, provider `default_tags` project=tms·managed_by=terraform·stack=tms-ops-dashboard)·`outputs.tf`(빈 파일)
- [X] T003 [P] `infra/stacks/tms-ops-dashboard/variables.tf`: 모든 변수에 `description`·`type`. 항목은 다음과 같다.
  - `quick_admin_user_name` (string, 기본 `"952900391026"`, Quick 권한 주체. 루트 정리 때 바꿈, research R11)
  - `data_source_enabled` (bool, 기본 false, research R10)
  - `db_instance_identifier` (기본 `"tms-db"`)
  - `db_name` (기본 `"tms"`)
  - `db_reader_secret_name` (기본 `"tms/ops-dashboard/db-reader"`)
  - `refresh_interval` (기본 `"MINUTE30"`)
  - `lookback_days` (기본 2)
- [X] T004 [P] `services/ops-dashboard/README.md` 뼈대: 목적(팀용 지표 추이, 역할 구분 표), 절 제목 "적용 순서" · "비밀번호 넣기" · "콘솔 단계" · "백업" · "운영"(내용은 T048·T051에서 채움)
- [X] T005 [P] `.github/CODEOWNERS`에 `/infra/stacks/tms-ops-dashboard/  @SungChul23`, `/services/ops-dashboard/  @SungChul23`, `/services/ops-collect/  @SungChul23` 추가. `AGENTS.md` 저장소 구조에 `tms-ops-dashboard/`(팀 운영 현황판: Quick VPC 연결 + 데이터 소스 + 데이터셋·갱신, 020)과 `services/ops-dashboard/`(현황판 기준선 SQL·백업·문서, A, 020) 한 줄씩, `services/ops-collect/`(현황판 요약 수집 Lambda: B·C·D·비용 → JSONL, A, 020) 한 줄, S3 경로 규칙 절에 "현황판 버킷 `smokestack-tms-ops-952900391026`은 원본과 따로다. 수집 Lambda만 `ops/`에 쓰고 Quick·Athena가 읽는다. Athena 결과 `athena-results/`는 7일 뒤 삭제" 한 줄 추가
- [X] T006 [P] 수집 Lambda 뼈대 `services/ops-collect/handler.py`(진입점 `handler(event, context)`: 입력 `{"date": "YYYY-MM-DD"}` 또는 `{"from", "to"}`, 없으면 KST 어제. 날짜마다 `collect_daily`·`pipeline_run`·`agent_daily`·`cost_daily` 네 가지를 차례로 하되 하나가 실패해도 나머지를 하고, 끝에 실패가 있으면 예외로 알람이 울리게 한다. 로그는 요약만: 종류별 행 수·쓴 키·소요 시간), `services/ops-collect/summarize.py`(빈 함수), `services/ops-collect/tests/conftest.py`, `services/ops-collect/pyproject.toml`(pytest만, 런타임 의존성 없음)

---

## Phase 2: Foundational (모든 탭의 전제)

**Purpose**: DB 계정, 네트워크, VPC 연결, 비밀, 데이터 소스. US1·US2 데이터셋은 모두 이 연결을 쓴다.

**⚠️ CRITICAL**: 이 단계가 끝나야 데이터셋을 만들 수 있다.

- [X] T007 `services/dashboard-load/migrations/011_ops_views.sql` 앞부분(계정·권한)을 만든다. 설명 주석은 spec 020 data-model §7, IAM 인증 불가로 비밀번호 계정, research R3이다.
  - `DO $$ … IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tms_ops_reader') THEN CREATE ROLE tms_ops_reader LOGIN CONNECTION LIMIT 5; END IF; … $$`. 비밀번호는 넣지 않는다.
  - `ALTER ROLE tms_ops_reader SET default_transaction_read_only = on;`
  - `GRANT USAGE ON SCHEMA ml TO tms_ops_reader;`
  - 뷰 SELECT 권한은 뷰를 만드는 작업(T020·T021·T022·T029·T030) 끝에 각 뷰 이름으로만 준다(`GRANT SELECT ON ALL TABLES`를 쓰지 않는다)
- [X] T008 `services/dashboard-load/tests/test_ops_views.py`에 픽스처 `ops_seed(pg)`를 만든다. 마이그레이션 001~011을 적용하고 019 테이블에 가짜 행을 넣는다.
  - `ml.run` 2행: 12:30 sox_clf 실행, 15:30 nox_clf 실행. `slots`에 `{"nox_clf": {"status": "ok", "ms": 24802}}` 형태
  - `ml.decision`·`ml.prediction`(`"values"`에 `entry_prob_60m`·`entry_pred_60m`·`threshold`): 다음 경우를 각각 1행 이상 넣는다. 잡음, 놓침, 헛경보, 미진입 맞춤, 채점 불가(+60분 관측 없음), 못 봄(`rule='status_not_ok'`·`ratio_pct` null), 못 봄(`rule='insufficient_history'`), 이미 90 이상(`ratio_pct=95`, 커버리지 제외), 모델 없음
  - `obs.measurement_30m`: +30·+60분 실제 값
- [X] T009 시험 `test_ops_reader_is_read_only(pg, ops_seed)`(SC-003):
  - `tms_ops_reader`로 세션을 바꾼다(`SET ROLE`).
  - `INSERT INTO ml.run`·`SELECT FROM ml.decision`·`CREATE TABLE ml.t`가 실패하는지 본다.
  - 뷰 SELECT는 성공하는지 본다(뷰가 아직 없으면 T020 뒤 통과).
  - `services/dashboard-load/tests/test_ops_views.py`
- [X] T010 [P] `infra/stacks/tms-network/security_groups.tf`에 다음을 더한다(research R4).
  - `aws_security_group.this` 맵에 `quick = "Quick network interfaces - RDS 5432 only (020)"`
  - `aws_vpc_security_group_egress_rule.quick_to_db`: tcp 5432, `referenced_security_group_id = local.sg.db`
  - `aws_vpc_security_group_ingress_rule.quick_from_db_return`: tcp 0-65535, `referenced_security_group_id = local.sg.db`. 설명은 "Return traffic (Quick ENI SG is not stateful)"
  - `aws_vpc_security_group_ingress_rule.db_from_quick`: `security_group_id = local.sg.db`, tcp 5432, `referenced_security_group_id = local.sg.quick`
  - `terraform fmt`·`validate`
- [X] T011 [P] `infra/stacks/tms-ops-dashboard/network.tf`:
  - data `aws_vpc`(`tms-vpc`), `aws_subnet` `tms-db-a`·`tms-db-c`, `aws_security_group` `tms-quick`
  - IAM 역할 `tms-quick-vpc`(신뢰 `quicksight.amazonaws.com`, `sts:AssumeRole`). 인라인 정책:
    - `ec2:DescribeSecurityGroups`·`ec2:DescribeSubnets`는 `*`
    - `ec2:CreateNetworkInterface`·`ec2:DeleteNetworkInterface`·`ec2:ModifyNetworkInterfaceAttribute`는 서브넷 2개·보안 그룹·`network-interface/*` ARN으로 좁힌다(plan 부여 권한 표)
  - `aws_quicksight_vpc_connection` `tms-ops-dashboard`(subnet 2개, SG 1개, `role_arn`)
- [X] T012 [P] `infra/stacks/tms-ops-dashboard/secret.tf`: `aws_secretsmanager_secret` 이름 `var.db_reader_secret_name`. 설명은 `{"username": "tms_ops_reader", "password": …} — 값은 사람이 put-secret-value로 넣는다 (020 research R3)`. **`aws_secretsmanager_secret_version`은 만들지 않는다.** 자동 교체도 걸지 않는다
- [X] T013 `infra/stacks/tms-ops-dashboard/data_source.tf`(`count = var.data_source_enabled ? 1 : 0`):
  - `aws_quicksight_data_source` id `tms-ops-rds`, type `RDS`
  - `parameters.rds { instance_id = var.db_instance_identifier, database = var.db_name }`
  - `credentials { secret_arn = aws_secretsmanager_secret.db_reader.arn }`
  - `vpc_connection_properties { vpc_connection_arn = aws_quicksight_vpc_connection.this.arn }`
  - `ssl_properties { disable_ssl = false }`
  - `permission`에 Quick 사용자 `arn:aws:quicksight:ap-northeast-2:952900391026:user/default/${var.quick_admin_user_name}`, 데이터 소스 관리 동작 전부
  - `outputs.tf`에 `vpc_connection_arn`, `secret_name`, `data_source_arn`(없으면 null)을 더한다. 그리고 `terraform fmt`·`validate`
- [X] T014 [P] `infra/stacks/tms-ops-dashboard/collect.tf`:
  - 현황판 버킷 `smokestack-tms-ops-952900391026`(퍼블릭 차단, SSE-S3, 버전 관리 끔, 수명 주기는 `athena-results/` 7일만)
  - `module "ops_collect"`(소스 `../../modules/scheduled-collector`): 이름 `tms-ops-collect`, `source_dir = services/ops-collect`, `handler = handler.handler`, Python 3.12, 제한 시간 300초, `bucket_arn = null`, `schedule_expression = "cron(0 10 * * ? *)"`, 시간대 `Asia/Seoul`, 알람 토픽 `tms-collector-alerts`
  - `additional_policy_statements`(research R12 권한): 원본 버킷 두 prefix의 GetObject·ListBucket(prefix 조건), 현황판 버킷 `ops/*` PutObject, `/tms/app/agent` 로그 그룹 `logs:StartQuery`·`logs:GetQueryResults`, `ce:GetCostAndUsage` `*`
  - 환경 변수 `RAW_BUCKET`, `OPS_BUCKET`, `AGENT_LOG_GROUP=/tms/app/agent`
- [X] T015 [P] `infra/stacks/tms-ops-dashboard/athena.tf`:
  - Glue DB `tms_ops`
  - Athena 작업 그룹 `tms-ops`(결과 `s3://<현황판 버킷>/athena-results/`, 설정 강제)
  - IAM 역할 `tms-quick-athena`(신뢰 `quicksight.amazonaws.com`, plan 권한 표 그대로)
  - `aws_quicksight_data_source` `tms-ops-athena`(type `ATHENA`, `parameters.athena { work_group = "tms-ops", role_arn = … }`, `count`는 `data_source_enabled`, permission은 `quick_admin_user_name`)
  - Glue 테이블은 이야기별 작업(US3·US4)에서 더한다
- [X] T016 사람: 적용 1~6단계를 한다(quickstart §1). 6단계에서 수집 Lambda·현황판 버킷·Athena 데이터 소스도 함께 생긴다.
  1. `tms-network` plan·apply
  2. `migrate --dry-run`으로 011만 나오는지 본 뒤 `migrate` (뷰가 아직 없어도 계정·권한은 적용됨. 뷰 작업 뒤 다시 migrate)
  3. `tms-ops-dashboard` apply(`data_source_enabled=false`), VPC 연결 `AVAILABLE` 확인
  4. 비밀번호를 DB `ALTER ROLE`과 `put-secret-value`로 넣는다(셸 기록에 남기지 않게)
  5. Quick 콘솔 Security & permissions에서 비밀을 선택
  6. `data_source_enabled=true` apply, 데이터 소스 `CREATION_SUCCESSFUL` 확인

  **주의**: 011은 뷰 작업(T020~T022, T029~T030)을 모두 넣은 뒤 한 번에 migrate하는 것이 깔끔하다. 순서는 T020~T022·T029~T030 → T016으로 한다.

**Checkpoint**: Quick 데이터 소스가 `tms_ops_reader`로 연결되고, 그 계정은 쓰기·원본 읽기가 실패한다.

---

## Phase 3: User Story 1 — E가 모델이 실제로 잘 맞히는지 매일 본다 (Priority: P1) 🎯 MVP

**Goal**: 모델 탭: 회차·모델별 채점(맞춤·놓침·헛경보·채점 불가), 재현율·정밀도·회차당 헛경보, 커버리지(못 본 이유), 잡음·놓침 사례 표

**Independent Test**: 12-01 15:30 NOx = 잡음 5 · 미진입 맞춤 1,579 · 놓침 6 · 헛경보 21 · 채점 불가 69, 재현율 45% · 정밀도 19%. 12:30 SOx = 잡음 0 · 헛경보 3, 재현율 "계산 불가". 커버리지 15:30 NOx = 모델이 봄 11(잡음 5) · 상태 이상 10 · 이력 부족 2 (SC-001)

### Tests for User Story 1 ⚠️

> 먼저 쓰고 실패를 본다.

- [X] T017 [P] [US1] 시험 `test_model_score_counts(pg, ops_seed)`:
  - 시드한 회차에서 `ml.v_ops_model_score`의 `tp`·`tn`·`fp`·`fn`·`unscored`·`n_pred`가 시드 기대값과 같은지 본다.
  - 회귀 슬롯 행이 없으면 `reg_n = 0`인지 본다.
  - 진입 예측을 `entry_pred_60m`(모델 판단)으로 센다. 확률이 임계값과 같거나 근처여도 응답 값을 따르는지 본다.
  - `services/dashboard-load/tests/test_ops_views.py`
- [X] T018 [P] [US1] 시험 `test_coverage_reasons(pg, ops_seed)`:
  - `reason`이 `모델이 봄`·`상태 이상`·`이력 부족`·`모델 없음` 중 하나인지 본다.
  - 기준 비율이 90 이상인 행은 세지 않는지 본다.
  - `n_caught`는 모델이 봄 ∧ 진입 예측만 세는지 본다.
  - `services/dashboard-load/tests/test_ops_views.py`
- [X] T019 [P] [US1] 시험 `test_cases_types(pg, ops_seed)`:
  - `case_type`이 `잡음`·`놓침`·`헛경보`·`못 봄`만 나오는지 본다.
  - 미진입 맞춤과 채점 불가 행은 나오지 않는지 본다.
  - `region`·`facility`·`stack_no`는 `stack_key`를 `|`로 나눈 값인지 본다.
  - `못 봄`은 `model_id`·`slot`이 null인지 본다.
  - `services/dashboard-load/tests/test_ops_views.py`

### Implementation for User Story 1

- [X] T020 [US1] `011_ops_views.sql`에 `ml.v_ops_model_score`를 만든다(data-model §2).
  - 단위: `measured_at × item × slot × model_id`
  - 조인: `ml.prediction p JOIN ml.v_decision_outcome o USING (measured_at, stack_key, item)`
  - 칸: `measured_at`, `measured_date`(`measured_at::date`), `item`, `slot`, `model_id`, `threshold`(`max(("values"->>'threshold')::float8)`), `n_pred`
  - 분류(`slot LIKE '%\_clf'`)는 `tp`·`tn`·`fp`·`fn`을 다음 식으로 센다. 진입 예측 = `("values"->>'entry_pred_60m')::int = 1`
    - `tp`: 진입 예측 ∧ `actual_entry_60m`
    - `tn`: ¬진입 예측 ∧ `actual_entry_60m IS FALSE`
    - `fp`: 진입 예측 ∧ `actual_entry_60m IS FALSE`
    - `fn`: ¬진입 예측 ∧ `actual_entry_60m`
  - `unscored`: `actual_entry_60m IS NULL`
  - 회귀(`%\_reg`)의 `reg_n`·`reg_abs_err_sum`은 `|("values"->>'pred_ratio_60m')::float8 − o.actual_ratio_60m|`로, 둘 다 null이 아닌 행만 센다
  - `GRANT SELECT ON ml.v_ops_model_score TO tms_ops_reader;`
  - T017 통과
- [X] T021 [US1] `011_ops_views.sql`에 `ml.v_ops_coverage`를 만든다(data-model §3).
  - 대상: `ml.v_decision_outcome` 중 `actual_entry_60m AND (ratio_pct < 90 OR ratio_pct IS NULL)`
  - `reason` = `CASE WHEN entry_prob_60m IS NOT NULL THEN '모델이 봄' WHEN rule = 'status_not_ok' THEN '상태 이상' WHEN rule = 'insufficient_history' THEN '이력 부족' ELSE '모델 없음' END`
  - `n_entered` = count
  - `n_caught` = 모델이 봄 ∧ 그 항목 분류 슬롯(`item || '_clf'`) 예측의 `entry_pred_60m = 1`
  - 단위: `measured_at × item × reason`
  - `GRANT SELECT`
  - T018 통과
- [X] T022 [US1] `011_ops_views.sql`에 `ml.v_ops_cases`를 만든다(data-model §4).
  - `ml.v_decision_outcome` LEFT JOIN 분류 예측(`slot = item || '_clf'`)
  - `case_type`:
    - `잡음`: 진입 예측 ∧ 실제 진입
    - `놓침`: 확률 있음 ∧ ¬진입 예측 ∧ 실제 진입
    - `헛경보`: 진입 예측 ∧ 실제 진입 IS FALSE
    - `못 봄`: 확률 없음 ∧ (ratio_pct < 90 OR null) ∧ 실제 진입
    - 그 밖은 제외
  - 칸: `measured_at`, `measured_date`, `item`, `case_type`, `stack_key`, `split_part(stack_key,'|',1..3)` → `region`·`facility`·`stack_no`, `model_id`, `slot`, `stage`, `rule`, `ratio_pct`, `entry_prob_60m`, `actual_ratio_30m`, `actual_ratio_60m`
  - `GRANT SELECT`
  - T019 통과
- [X] T023 [P] [US1] `infra/stacks/tms-ops-dashboard/data_sets.tf`(`count`는 `data_source_enabled`): 데이터셋 3개 `ops-model-score`·`ops-coverage`·`ops-cases`
  - `import_mode = "SPICE"`, `physical_table_map.relational_table`(schema `ml`, 뷰 이름)
  - `input_columns`는 contracts/ops-datasets.md §3 형식을 그대로 쓴다(DATETIME·STRING·INTEGER·DECIMAL)
  - `refresh_properties`의 증분 기준 칸은 `measured_at`, 되돌아보기는 `var.lookback_days` DAY
  - `permissions`는 `quick_admin_user_name`
  - `aws_quicksight_refresh_schedule` 3개: `refresh_type = "INCREMENTAL_REFRESH"`, `interval = var.refresh_interval`, timezone `Asia/Seoul`
  - `terraform fmt`·`validate`
- [X] T024 [P] [US1] `services/ops-dashboard/baseline.sql`에 quickstart §2의 ①②④ 쿼리와 기대값 주석을 넣는다(사업장명 없이 숫자만)
- [X] T025 [US1] 사람: migrate 011 → `data_source_enabled=true` apply로 데이터셋 3개를 만든다 → 첫 전체 가져오기 성공 확인 → `baseline.sql` ①②④를 실행해 기대값과 같은지 본다(④는 0행). 다르면 research에 적는다
- [X] T026 [US1] 사람(작성자): Quick 콘솔에서 분석 "팀 운영 현황판" 시트 "모델"을 만든다.
  - **R13(12-02)로 바뀜**: 시트 5개(T026·T034·T041·T047의 화면)를 `services/ops-dashboard/definition/build.py`로 만들고 사람이 `deploy.py`로 배포한다. 아래 탭 내용은 build.py에 옮겼다
  - 계산 필드(data-model §2 표 그대로, 기간 합계식)
    - 재현율: `ifelse(sum(tp)+sum(fn)=0, NULL, sum(tp)/(sum(tp)+sum(fn)))`
    - 정밀도
    - 회차당 헛경보: `sum(fp)/distinct_count(measured_at)`
    - 채점 비율
  - 맨 위 KPI 카드: 재현율·정밀도·회차당 헛경보. NULL이면 "계산 불가(실제 진입 없음/진입 예측 없음)" 문구. 목표가 정해지기 전에는 색 없이 전주 대비만
  - 날짜·모델별 추이 그래프
  - 커버리지 막대(이유별)
  - 사례 표(`case_type` 필터 기본 잡음·놓침)
  - 필터: 항목·모델·기간
  - 대시보드로 게시
- [X] T027 [US1] 사람: 대시보드에서 quickstart §3 모델 항목을 확인한다(15:30 NOx 5·6·21·69, 45%·19% / 12:30 SOx 0·3, "계산 불가" / 커버리지 11·10·2 / 사례 표). 팀원 한 명이 "어제 놓친 위험과 이유"를 SQL 없이 1분 안에 찾는지 본다(SC-002). 결과(숫자만)를 `specs/a-platform/020-team-ops-dashboard/research.md` 끝 "검증 기록"에 적는다

**Checkpoint**: 모델 탭만으로 E가 쓸 수 있다(MVP).

---

## Phase 4: User Story 2 — A가 추론 파이프라인이 끊김 없이 도는지 본다 (Priority: P1)

**Goal**: 플랫폼 탭: 실행 수·소요 시간·호출 시간, 판정 분포·판단 보류 비율, 기대 회차 대비 성공 회차

**Independent Test**: 12-01 실행들의 소요 시간과 15:30 칸 판정 분포(판단 보류 1,480 · 정상 2,443 · 주의 94 · 경고 51 · 위험 11 · 초과 2)가 실행 기록과 같다

### Tests for User Story 2 ⚠️

- [X] T028 [P] [US2] 시험 `test_stage_and_run(pg, ops_seed)`:
  - `ml.v_ops_stage`의 단계별 `n`이 시드 판정 수와 같은지 본다(단계는 `정상`·`주의`·`경고`·`위험`·`초과`·`판단 보류`만).
  - `ml.v_ops_run`의 `duration_s` = finished − started, `invoke_ms` = 슬롯 `ms` 합, `n_slots_ok`, `n_hold` = `stage_counts->>'판단 보류'`를 본다.
  - `started_at`이 KST 벽시계로 바뀌었는지 본다.
  - `services/dashboard-load/tests/test_ops_views.py`

### Implementation for User Story 2

- [X] T029 [US2] `011_ops_views.sql`에 `ml.v_ops_stage`를 만든다(data-model §5). `ml.decision`을 `measured_at × item × stage`로 count한다. 칸은 `measured_at`, `measured_date`, `item`, `stage`, `n`이다. `GRANT SELECT`
- [X] T030 [US2] `011_ops_views.sql`에 `ml.v_ops_run`을 만든다(data-model §6).
  - 칸: `run_id`, `as_of`, `run_date`(`as_of::date`), `started_at`·`finished_at`(`AT TIME ZONE 'Asia/Seoul'`), `duration_s`(`extract(epoch …)`), `invoke_ms`(`(SELECT sum((v->>'ms')::int) FROM jsonb_each(slots) AS e(k, v))`), `n_slots_ok`(`v->>'status' = 'ok'` 수), `n_targets`, `n_eligible`, `n_hold`(`coalesce((stage_counts->>'판단 보류')::int, 0)`), `result`, `rules_version`
  - `GRANT SELECT`
  - T028 통과
- [X] T031 [P] [US2] `infra/stacks/tms-ops-dashboard/data_sets.tf`에 `ops-stage`(증분 기준 `measured_at`)·`ops-run`(증분 기준 `as_of`) 데이터셋과 갱신 예약을 T017과 같은 방식으로 더한다. `input_columns`는 contracts §3. `terraform fmt`·`validate`
- [X] T032 [P] [US2] `services/ops-dashboard/baseline.sql`에 quickstart §2 ③ 쿼리와 기대값을 더한다
- [X] T033 [US2] 사람: migrate·apply 뒤 데이터셋 2개 첫 가져오기 → `baseline.sql` ③ 대조
- [X] T034 [US2] 사람(작성자): 같은 분석에 시트 "플랫폼"을 만든다.
  - KPI 카드: 오늘 실행 수, 평균 소요 시간, 판단 보류 비율
  - 매개변수 "예약 켜짐 시작일": 기대 회차 = 그 날짜 이후 날짜 수 × 48, 성공 회차 = `distinct_count(as_of)`, research R9
  - 날짜별 실행 수·소요 시간 추이, 판정 분포 누적 막대
  - 예약이 꺼진 날은 "예약 꺼짐"으로 보이게 하고 실패로 표시하지 않는다(Edge case)
  - 대시보드 다시 게시
- [X] T035 [US2] 사람: quickstart §3 플랫폼 항목을 확인하고 검증 기록에 적는다

**Checkpoint**: 모델·플랫폼 탭 완료(RDS 쪽 끝).

---

## Phase 5: User Story 3 — B·C가 수집 누락률과 데이터 계약을 본다 (Priority: P1)

**Goal**: 수집 탭(일별 누락률 vs 1%), 데이터 계약 탭(Silver·ML-ready 실행, 계약 검사 통과·위반)

**Independent Test**: 최근 7일 `tms_ops.collect_daily`가 각 `report.json`과 같고, 12-01 `pipeline_run`이 `silver2/_runs` 기록과 같다(quickstart §3-1)

### Tests for User Story 3 ⚠️

- [X] T036 [P] [US3] `services/ops-collect/tests/test_collect_daily.py`:
  - 여러 줄 JSON 리포트 픽스처(`{"target_date_kst": "2026-12-01", "folders_in_day": 48, "slots": {"expected": 48, "missing_count": 0, "missing": []}, "inspect_fail": 0, "meta_missing": 0, "raw_missing": 0, "generated_at": …}`)를 한 줄 JSON 한 행으로 바꾸는지 본다(`missing_rate = missing_count/expected`, `source_key` 포함).
  - 리포트가 없는 날짜는 행 없이 "없음"으로 기록하는지 본다.
- [X] T037 [P] [US3] `services/ops-collect/tests/test_pipeline_run.py`:
  - Silver 기록(`rows`, `duplicate_keys`, `range`), ML-ready 기록, 검사 기록(`result: passed`, `violations: []`, `mode: observe`, `expect_source: ktms_synth`)을 `kind`·`data_source`·`n_violations`·`duration_s`로 바꾸는지 본다.
  - `dt`는 `started_at`의 KST 날짜인지 본다.
  - 같은 날짜를 두 번 돌려도 같은 키(`ops/pipeline_run/dt=D/part.jsonl`) 한 파일인지 본다.

### Implementation for User Story 3

- [X] T038 [US3] `services/ops-collect/summarize.py`에 `collect_daily(s3, raw_bucket, day)`·`pipeline_runs(s3, raw_bucket, day)`(폴더 5개 목록 중 `started_at` KST 날짜가 그날인 기록)를 만들고, `handler.py`에서 `ops/collect_daily/dt=D/part.jsonl`·`ops/pipeline_run/dt=D/part.jsonl`로 덮어쓴다. T036·T037 통과
- [X] T039 [US3] `infra/stacks/tms-ops-dashboard/athena.tf`에 Glue 테이블 `tms_ops.collect_daily`·`tms_ops.pipeline_run`을 더한다. 칸은 data-model §8 그대로이고, 다음과 같이 설정한다.
  - `org.openx.data.jsonserde.JsonSerDe`
  - 위치 `s3://<현황판 버킷>/ops/<테이블>/`
  - 파티션 `dt` string, 프로젝션 `projection.dt.type=date`, `format=yyyy-MM-dd`, `range=2026-11-01,NOW`, `storage.location.template=…/dt=${dt}/`
  - `terraform fmt`·`validate`
- [X] T040 [P] [US3] `infra/stacks/tms-ops-dashboard/athena_data_sets.tf`에 데이터셋 `ops-collect`·`ops-pipeline`(Athena 데이터 소스, SPICE)과 매일 전체 갱신(11:00 KST)을 만든다. `input_columns`는 data-model §8 형식
- [X] T041 [US3] 사람: apply → 수집 Lambda 지난 기록 채우기(quickstart §1의 6-1) → Athena 대조(§3-1 첫 두 쿼리) → 시트 "수집"과 "데이터 계약"을 만든다.
  - "수집": 누락률 KPI 카드(목표 ≤ 1%, 넘으면 "목표 미달" 글자+색), 날짜별 누락률·누락 칸 추이
  - "데이터 계약": 실측·합성별 실행 결과, 검사 통과·위반, 행 수·중복 키 추이
  - 게시 후 검증 기록에 숫자를 적는다

**Checkpoint**: B·C 탭 완료

---

## Phase 6: User Story 4 — D의 에이전트 사용과 팀 비용을 본다 (Priority: P1)

**Goal**: 에이전트 탭(질문 수·가드 차단·응답 시간), 플랫폼 탭 비용(서비스별 일 비용, 월 누계 vs 예산)

**Independent Test**: 하루치 `agent_daily`가 Logs Insights 직접 쿼리 결과와 같고, `cost_daily` 합계가 비용 탐색기(크레딧 전)와 같다

### Tests for User Story 4 ⚠️

- [X] T042 [P] [US4] `services/ops-collect/tests/test_agent_daily.py`:
  - 가짜 Logs Insights 응답(`start_query` → `get_query_results` `Complete`)을 `day`·`event`·`n`·`n_blocked`·`latency_ms_avg`·`latency_ms_p95` 행으로 바꾸는지 본다.
  - 쿼리 범위가 KST 그날 00:00~24:00인지 본다.
  - 결과가 없으면 0행(파일은 빈 파일)인지 본다.
  - 상태가 `Failed`·`Timeout`이면 그 종류만 실패로 남기는지 본다.
- [X] T043 [P] [US4] `services/ops-collect/tests/test_cost_daily.py`:
  - 가짜 `get_cost_and_usage` 응답을 `day`·`service`·`cost_usd` 행으로 바꾸는지 본다.
  - 요청 필터가 `RECORD_TYPE`이 Credit·Refund가 **아닌** 것인지, 그룹이 `SERVICE`인지 본다.
  - 0원 서비스는 빼는지 본다.

### Implementation for User Story 4

- [X] T044 [US4] 사람·조사: D 102 브랜치 `services/dashboard-agent/app/chat.py`·`guard`에서 `agent_ask`·`agent_guard` 활동 줄의 응답 시간·차단 필드 이름을 확인해 data-model §8 `agent_daily`에 적는다(이름만, 질문 문장은 다루지 않음)
- [X] T045 [US4] `services/ops-collect/summarize.py`에 다음을 만든다. 그리고 `handler.py`에서 `ops/agent_daily/dt=D/part.jsonl`·`ops/cost_daily/dt=D/part.jsonl`로 덮어쓴다. T042·T043 통과
  - `agent_daily(logs, group, day)`: Logs Insights 쿼리 `filter log_type = "activity" | stats count(*) …, pct(<응답 시간>, 95) by event`, 끝날 때까지 몇 초 간격으로 확인, 최대 60초
  - `cost_daily(ce, day)`: 비용 탐색기는 리전 `us-east-1` 클라이언트
- [X] T046 [US4] `infra/stacks/tms-ops-dashboard/athena.tf`에 Glue 테이블 `tms_ops.agent_daily`·`tms_ops.cost_daily`(T037과 같은 방식), `athena_data_sets.tf`에 데이터셋 `ops-agent`·`ops-cost` + 매일 갱신. `fmt`·`validate`
- [X] T047 [US4] 사람: apply → 수집 Lambda 지난 기록 채우기(에이전트는 14일 안) → Athena 대조(§3-1 뒤 두 쿼리) → 시트 "에이전트"를 만들고 "플랫폼"에 비용 영역을 더한다.
  - "에이전트": 질문 수·차단 수·응답 시간 p95 추이. 102 배포 전이면 "기록 없음" 문구
  - 비용 영역: 서비스별 일 비용 누적 막대, 월 누계 vs $200 KPI 카드, Quick 요금 줄
  - 게시 후 검증 기록에 적는다

**Checkpoint**: 역할 5개 탭이 모두 보인다(MVP 완료)

---

## Phase 7: User Story 5 — 팀원과 멘토가 현황판을 열람한다 (Priority: P2)

**Goal**: 보기 권한으로 초대, 고칠 수 없음. 루트 관리 정리

**Independent Test**: 보기 권한 사용자가 대시보드를 열 수 있고 데이터셋·데이터 소스·분석을 고칠 수 없다(SC-005)

- [X] T048 [US5] `services/ops-dashboard/README.md` "운영"에 초대 정책을 적는다.
  - 작성자 1~2명(A·E), 나머지 팀원·멘토는 보기 역할
  - 체험 뒤 요금(사용자당 월 $40 + 계정당 월 $250)
  - 체험 종료 전 결정
- [ ] T049 [US5] 사람: IAM 사용자로 Quick 관리자를 하나 만들고(루트가 초대), `infra/stacks/tms-ops-dashboard` 변수 `quick_admin_user_name`을 그 사용자로 바꿔 apply(권한 주체 교체) → 루트의 역할을 낮춘다(research R11). 끝나면 plan Complexity Tracking의 루트 행을 "해소"로 고친다
- [ ] T050 [US5] (R15: 이메일 초대 대신 IAM 자기 등록 + 계정 링크 공유로 바꿈. 12-03 2명 등록, 나머지 진행 중. 보기 사용자가 고칠 수 없는지 확인 남음) 사람: 팀원(보기)·멘토(보기)를 초대하고 대시보드를 공유한다. 보기 사용자가 데이터셋·분석을 고칠 수 없는지 확인한다(SC-005)

---

## Phase 8: Polish & Cross-Cutting

- [X] T051 [P] `services/ops-dashboard/README.md`를 채운다: 적용 순서(quickstart §1 요약), 비밀번호 넣기(셸 기록 끄기·`put-secret-value`·`ALTER ROLE`, 값은 어디에도 적지 않음), 콘솔 단계(Secrets Manager 허용·분석·게시), 백업, 운영(RDS 꺼짐, 비밀번호 교체, 체험 종료)
- [X] T052 (R13으로 대체: 정의 코드가 저장소 원본이라 묶음 백업은 하지 않아도 된다) 사람: 대시보드 자산 묶음을 내보낸다(`start-asset-bundle-export-job`, `QUICKSIGHT_JSON`, `--include-all-dependencies`). 5분 안에 받아 `services/ops-dashboard/bundle/`에 푼다 → AI가 비밀번호·이메일·비밀 값이 없는지 검사(`grep -iE "password|@|secret"`) → 커밋
- [X] T053 [P] `specs/a-platform/020-team-ops-dashboard/research.md` 끝에 "검증 기록"(T027·T035 숫자, 갱신 지연 실측, SC-004)을 정리하고 spec Status를 갱신한다
- [X] T054 [P] `infra/stacks/tms-ops-dashboard`, `infra/stacks/tms-network`에서 `terraform fmt -recursive`·`validate`. `services/dashboard-load` 시험 전체 통과(`TEST_PG_*`)
- [ ] T055 PR 준비: spec·plan·tasks·코드 함께. 리뷰 순서 링크(spec부터). 본문에 `Closes #106`. 예외 세 가지(Complexity Tracking)를 리뷰어가 볼 수 있게 요약

---

## Phase 9: User Story 6 — B가 연기 라이브가 하루 동안 어떻게 돌았는지 본다 (Priority: P2, 2026-12-09 #138)

**Goal**: 현황판에 "B · 연기 라이브" 탭(KPI 송출 효율 하나)을 더하고, CCTV 화면에 지금 시청 수를 보인다(research R16).

**Independent Test**: quickstart §7 — 12-09 하루를 다시 만들어 탭 숫자가 S3 경보 파일 수·IVS `LiveInputTime` 합과 같다(SC-008).

- [X] T056 [P] [US6] spec·research R16·data-model §8 표 3개·contracts §4-1·§5·quickstart §7을 고친다
- [X] T057 [P] [US6] `services/ops-collect/tests/test_smoke_live.py`: 카메라 순서·채널 ID, 그날(KST) 확정 경보만·그날 전에 고친 파일은 열지 않음·사진 경로 없음, UTC 두 날짜에 걸친 분 세기·그날 뒤 시작한 run 건너뜀, 1분 송출 효율·5분 행·지표 여러 쪽. `tests/test_handler.py`: 세 표가 원천을 날짜마다 한 번만 읽음, 실패가 다른 종류를 막지 않음
- [X] T058 [US6] `services/ops-collect/smoke_live.py` + `handler.py` 종류 3개(`smoke_live_daily`·`smoke_event`·`smoke_viewers_5m`), 환경 변수 `LIVE_BUCKET`·`SMOKE_CAMERAS_PARAM`. 시험 25개 통과, 12-09를 읽기만 로컬 실행으로 확인(R16)
- [X] T059 [US6] `infra/stacks/tms-ops-dashboard`: Glue 표 3개(`athena.tf`, `timestamp` 형), 데이터셋 3개(`athena_data_sets.tf`), 수집 Lambda 환경 변수·권한(기록 버킷 `runs/`·`events/` 목록, `events/` 읽기, SSM 설정 1개, `cloudwatch:GetMetricData`), 변수 2개. `fmt`·`validate`
- [X] T060 [US6] `services/ops-dashboard/definition/build.py`: 데이터셋 3개, 계산 필드(`broadcast_eff` 등), 시트 `bs` "B · 연기 라이브"(KPI 1 · 카메라별 표 · 날짜별 경보 · 날짜별 송출 효율 · 5분 동시 시청 · 경보 목록), 시험(탭 순서, KPI 하나)
- [ ] T061 [US6] 사람: quickstart §7 ①~⑤ (apply → 12-09 다시 만들기 → 데이터셋 새로 고침 → deploy.py → SC-008 대조)
- [X] T062 [US6] `services/dashboard-api/app/smoke_live.py` `/status`에 `viewers`(그 카메라 `control/viewers/`의 살아 있는 신호 수, 사람 정보 없음) + 시험. B 파일이라 B 리뷰
- [ ] T063 [US6] web-v3 CCTV 탭 LIVE 옆 "👁 N" (AI Studio 프롬프트, 별도 저장소)
- [ ] T064 B에게 송출 효율 목표 (안) ≥ 80% 확정 요청 → build.py 숫자·contracts §5 반영

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: 바로 시작. T001은 사람
- **Foundational (Phase 2)**: Setup 뒤. **#99 머지가 전제**(011이 009·010 뒤). T016(사람 적용)은 뷰 작업(T020~T022, T029~T030) 뒤에 한 번에 하는 것이 깔끔하다
- **US1 (Phase 3)**와 **US2 (Phase 4)**: 같은 마이그레이션 파일 `011_ops_views.sql`을 고쳐서 뷰 작업(T020~T022, T029~T030)은 차례로 한다. 시험(T017~T019, T028)과 Terraform(T023, T031)은 같이 할 수 있다
- **US3 (Phase 5)**·**US4 (Phase 6)**: Foundational 뒤. 수집 Lambda 파일 `summarize.py`·`handler.py`를 같이 고쳐서 US3 → US4 차례로
- **US5 (Phase 7)**: 역할 5개 탭 게시 뒤
- **Polish**: 원하는 이야기들 뒤

### User Story Dependencies

- US1: Foundational만
- US2: Foundational만 (US1과 같은 분석에 시트를 더함)
- US3: Foundational(수집 Lambda·Athena)
- US4: Foundational, US3(같은 수집 Lambda 파일)
- US5: US1~US4 게시

### Within Each User Story

- 시험 먼저(실패 확인) → 뷰 → 데이터셋 Terraform → 사람 적용 → 콘솔 화면 → 확인

### Parallel Opportunities

- Setup: T002·T003·T004·T005·T006
- Foundational: T010(tms-network)·T011·T012·T014·T015(tms-ops-dashboard 다른 파일)
- US1: T017·T018·T019(같은 시험 파일이지만 서로 다른 함수, 한 번에 작성 가능), T023·T024
- US2: T028, T031·T032
- US3: T036·T037, T040
- US4: T042·T043

---

## Parallel Example: User Story 1

```text
# 시험 세 개를 먼저 함께 쓴다
T017 test_model_score_counts / T018 test_coverage_reasons / T019 test_cases_types  (tests/test_ops_views.py)

# 뷰를 차례로 만든 뒤, Terraform과 기준선은 함께
T023 data_sets.tf (ops-model-score, ops-coverage, ops-cases)
T024 services/ops-dashboard/baseline.sql
```

---

## Implementation Strategy

### MVP (PoC) = 역할 5개 탭 전부 (2026-12-02 결정)

1. Phase 1 Setup → Phase 2 Foundational(코드: DB 계정·네트워크·VPC 연결·비밀·데이터 소스 두 개·수집 Lambda·현황판 버킷·Athena)
2. US1 모델 → US2 플랫폼(뷰·RDS 데이터셋) → US3 수집·계약 → US4 에이전트·비용(수집 Lambda·Athena 데이터셋)
3. 사람: 적용 1~6 + 지난 기록 채우기 → 기준선 대조(SC-001, quickstart §2·§3-1)
4. 역할 5개 탭 게시 → **멈추고 확인**: 각 담당이 자기 탭의 숫자가 원본과 같은지 본다
5. US5 초대·루트 정리 → 팀·멘토 열람

### 순서를 나눠 확인하고 싶을 때

- 모델 탭(US1)이 가장 먼저 원본 대조가 끝나는 지점이다. 여기서 한 번 멈춰 E와 보고 나머지로 넘어가도 된다.
- 에이전트 탭은 D 102 배포 전에는 빈 화면이다. 탭은 먼저 만들어 두고 배포 뒤 숫자를 확인한다.

### 운영 메모

- 추이 그래프는 019 예약을 켠 뒤 며칠이 쌓여야 의미가 있다(019의 일).
- 체험 종료 전에 계속 쓸지 정한다(T001 날짜 기준).
