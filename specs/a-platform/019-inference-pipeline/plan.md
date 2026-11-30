# Implementation Plan: 추론 파이프라인 틀

**Branch**: `99-a-추론-파이프라인-틀-구성-step-functionslambdasagemaker-서버리스-019` | **Date**: 2026-11-30 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/a-platform/019-inference-pipeline/spec.md`

## Summary

새 스택 `tms-inference`에 30분 예약(처음 꺼짐) → Step Functions → Lambda 4개(확인·피처·호출·저장) → SNS 흐름을 만든다. 피처는 Bronze를 대시보드 적재와 같은 함수로 읽고 C의 Silver 규칙·추론용 피처 함수(PR #61)를 그대로 부른다. SageMaker 서버리스 엔드포인트는 슬롯 4개(NOx·SOx × 분류·회귀)를 변수로 받아, **추론 코드 위치와 슬롯이 채워진 것만** 만든다. 이번 작업에서는 둘 다 비워 두므로 SageMaker 자원은 0개이고 호출 단계는 "건너뜀"으로 성공한다. 추론 로직(`inference.py`)은 만들지 않는다. 결과는 S3(정본)와 RDS 새 스키마 `ml`(복사본)에 남기고, 알림은 (굴뚝, 항목, 기준 시각)마다 한 번만 보낸다.

## Technical Context

**Language/Version**: Python 3.12 (Lambda), Terraform 1.15.8 + AWS provider 6.x(lock), SQL(PostgreSQL 16)

**Primary Dependencies**: boto3, pandas·pyarrow(AWS SDK for pandas 관리형 레이어, 피처 Lambda만), C 규칙 패키지 레이어 `tms-smokestack-guard-rules`(PR #61 포함 버전), pg8000 레이어(012, 저장 Lambda만). 새 외부 패키지 없음

**Storage**: S3 `sagemaker-ap-northeast-2-952900391026/serving/`(실행 파일·상태·추론 코드), 원본 버킷 `tms_cleansys/` 읽기만, RDS `ml` 스키마

**Testing**: pytest(가짜 S3·가짜 엔드포인트 응답·로컬 PostgreSQL 또는 SQL 문자열 검사), 수동 실행(quickstart §3), Athena 대조(§5)

**Target Platform**: AWS ap-northeast-2. 저장 Lambda만 VPC app 서브넷

**Project Type**: 인프라 스택 + 작은 Lambda 모듈 4개 + DB 마이그레이션 1개

**Performance Goals**: 새 데이터 없음 1분 안, 피처까지 5분 안(SC-002). 전국 굴뚝·항목 약 1,000행

**Constraints**: 단계 사이 페이로드 256KB → S3 경로로만. 서버리스 요청 4MB·60초 → 500행씩. 추론 코드가 없으면 엔드포인트를 만들 수 없음

**Scale/Scope**: Lambda 4, 상태 머신 1, 예약 1, SNS 1, 알람 1, (후속) 엔드포인트 최대 4

## Constitution Check

| 원칙 | 판정 | 근거 |
|---|---|---|
| I. 수집 연속성 | 통과 | 원본은 읽기만. 수집 스케줄·원본 버킷 무관. 원본 버킷에 쓰기·삭제 권한 없음 |
| II. 비밀값 비공개 | 통과 | RDS는 IAM 인증(비밀번호 없음). 로그에 원문·피처 값 없음 |
| III. 코드로, 적용은 사람 | 통과 | 전부 Terraform. 마이그레이션·apply·추론 코드 업로드는 사람. 권한 표 아래 |
| IV. 데이터 계약 우선 | 통과 | 피처는 C의 함수 그대로(계약 = PR #61 `INFERENCE_COLUMNS`). A↔E 엔드포인트 약속은 `contracts/inference-endpoint.md`로 먼저 정해 E 확인. RDS `ml` 표는 data-model §3, D에 읽기 권한으로 알림 |
| V. 정직한 비교 | 해당 없음(기록) | 모델 비교는 E. 흐름 확인용 모델은 채택이 아님을 spec·실행 기록(model_id)에 남김 |
| VI. 설명 가능한 결과 | 통과 | 결과 행마다 `run_id`·`model_id`·`code_uri`, 피처 파일 위치가 남아 출처를 따라갈 수 있음 |
| 운영: 비용 | 기록 | 꺼 둔 동안 ≈ $0, 켠 뒤 월 수 달러(research R9). 인터페이스 엔드포인트·NAT 추가 없음 |
| 운영: 외부 패키지 | 기록 | 새 패키지 없음(기존 레이어 3개 재사용) |

재점검(설계 뒤): 위반 없음.

### IAM 권한 (최소)

| 주체 | 권한 | 범위 | 이유 |
|---|---|---|---|
| `tms-lambda-inference-precheck` | `s3:GetObject` | 원본 `tms_cleansys/_state/latest.json`, sagemaker 버킷 `serving/state/latest.json` | 새 데이터 비교 |
| `tms-lambda-inference-features` | `s3:ListBucket`(prefix `tms_cleansys/*`), `s3:GetObject` | 원본 `tms_cleansys/*` | Bronze 읽기 |
| | `s3:PutObject` | `serving/runs/*` | 피처 파일 |
| `tms-lambda-inference-invoke` | `s3:GetObject`·`PutObject` | `serving/runs/*` | 피처 읽기·응답 쓰기 |
| | `sagemaker:InvokeEndpoint` | `endpoint/tms-inference-*` | 활성 슬롯 호출 |
| `tms-lambda-inference-save` | VPC 실행 관리형 정책, `s3:GetObject` | `serving/runs/*` | 결과 읽기 |
| | `rds-db:connect` | `dbuser:*/tms_inference` | `ml` 저장 |
| `tms-sfn-inference` | `lambda:InvokeFunction` | 4개 함수 | |
| | `rds:DescribeDBInstances` | `tms-db` | RDS 꺼짐 확인(012와 같음) |
| | `s3:PutObject` | `serving/state/latest.json` | 마지막 성공 기록 |
| | `sns:Publish` | 단계 변경 토픽, 운영 토픽 | 알림·실패 |
| `tms-scheduler-inference` | `states:StartExecution` | 상태 머신 | |
| `tms-sagemaker-inference` (실행 역할) | `s3:GetObject` | 슬롯 모델 경로들, `serving/code/*` | 모델·코드 받기 |
| | `ecr:GetAuthorizationToken`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer` | sklearn 이미지 | 컨테이너 받기 |
| | `logs:CreateLogStream`·`PutLogEvents` | `/aws/sagemaker/Endpoints/tms-inference-*` | 엔드포인트 로그 |

## Project Structure

### Documentation (this feature)

```text
specs/a-platform/019-inference-pipeline/
├── spec.md
├── plan.md
├── research.md          # R1~R9
├── data-model.md        # 슬롯, S3 파일, RDS 표, 단계 판정, 상태 머신 입출력
├── quickstart.md        # 마이그레이션 → apply → 수동 실행 → 로그 → 대조 → (후속) 추론 코드
├── contracts/
│   └── inference-endpoint.md   # A ↔ E: 요청·응답 (E 확인 필요)
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
infra/stacks/tms-inference/          # 새 스택
├── backend.tf  versions.tf  variables.tf  outputs.tf
├── main.tf             # 공통 data, 코드 zip, Lambda 4개 + 역할 + 로그 그룹
├── sagemaker.tf        # 실행 역할, 활성 슬롯별 모델·서버리스 설정·엔드포인트·로그 그룹
├── state_machine.tf    # 상태 머신, 예약(DISABLED), 실패 알람, SNS 토픽
└── storage.tf          # serving/runs/ 수명 주기(30일)

infra/stacks/tms-log-search/variables.tf   # pipeline_log_groups·state_machines 추가

services/tms-inference/              # 새 서비스 폴더 (A)
├── README.md
├── precheck.py   features.py   invoke.py   save.py   common.py
└── tests/

services/dashboard-load/migrations/009_ml.sql   # 스키마 ml, 표 4개, tms_inference

AGENTS.md, .github/CODEOWNERS       # 스택·서비스 목록 한 줄씩
```

- 피처 Lambda zip에는 `services/dashboard-load/load.py`와 `services/tms-silver/ktms_pipeline.py`를 함께 넣는다(012가 같은 방식으로 008 함수를 넣음). 복사본을 저장소에 두지 않는다.
- 추론 코드(`inference.py`)는 저장소에 만들지 않는다(E의 범위). 위치만 변수로 받는다.

**Structure Decision**: 대시보드 적재(012) 스택·서비스와 같은 구조(상태 머신이 RDS 확인과 SNS를 맡고 Lambda는 일만)를 따른다. 스택 이름은 하는 일 기준 `tms-inference`.

## 상태 머신 흐름

```
Precheck ─ has_new? ─ 아니오 → Succeed(no_new_data)
   │ 예
Features ─ n_eligible = 0? → Commit(상태 기록) → Succeed
   │
Invoke (슬롯 없음 → skipped_no_model)
   │
CheckDb ─ 꺼짐/준비 안 됨 → Commit → Succeed(rds_off)
   │
Save ─ changed 있음? → NotifyStage(SNS 단계 변경 토픽)
   │
Commit (aws-sdk:s3:putObject serving/state/latest.json) → Succeed
(어느 Task든 재시도 뒤 실패 → NotifyFailure(운영 토픽) → Fail)
```

## 적용 순서 (사람)

| 단계 | 바뀌는 것 | 영향 |
|---|---|---|
| ① `migrate` | RDS `ml` 스키마·계정 | 기존 표 무관 |
| ② `tms-inference` apply | Lambda·상태 머신·예약(꺼짐)·SNS·알람. SageMaker 0 | 없음 |
| ③ 수동 실행 | `serving/runs/`, `ml.run` | 없음 |
| ④ `tms-log-search` apply | 구독 필터 4개, 상태 머신 규칙 | 로그 양 소폭 증가 |
| 후속 | 추론 코드·슬롯 채움 → 엔드포인트 | 쓴 만큼 과금 |

의존: 피처 Lambda는 C PR #61이 머지되고 `tms-silver` apply로 규칙 레이어가 새 버전이 되어야 배포 후 동작한다. 머지 전에는 로컬 시험만 PR #61 브랜치 코드로 한다. **#61은 지금 main과 맞지 않아(`partial_history_usable`, research R10) C 수정 뒤 머지한다.** 다른 Lambda·스택·마이그레이션은 #61을 기다리지 않는다.

## Complexity Tracking

없음.
