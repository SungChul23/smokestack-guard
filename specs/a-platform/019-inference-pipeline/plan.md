# Implementation Plan: 추론 파이프라인 틀

**Branch**: `99-a-추론-파이프라인-틀-구성-step-functionslambdasagemaker-서버리스-019` | **Date**: 2026-11-30 (개정: 판정 단계·결과 버킷) | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/a-platform/019-inference-pipeline/spec.md`

## Summary

새 스택 `tms-inference`에 30분 예약(처음 꺼짐) → Step Functions → Lambda 5개(확인·피처·호출·판정·저장) → SNS 흐름과 결과 버킷을 만든다. 피처는 Bronze를 대시보드 적재와 같은 함수로 읽고 C의 Silver 규칙·추론용 피처 함수(PR #61)를 그대로 부른다. SageMaker 서버리스 엔드포인트는 슬롯 4개를 변수로 받아 **추론 코드 위치와 슬롯이 채워진 것만** 만든다(이번 작업에서는 0개). 모델은 확률·예측값·설명만 돌려주고, **최종 판정은 판정 단계가 규칙 파일(`rules.json`, 내용은 E)로 한 곳에서** 한다(멘토 자료의 Rule Engine, research R0·R11). 데이터가 부족한 굴뚝도 버리지 않고 "판단 보류"로 판정한다. 판정·예측은 결과 버킷 `gold/`(정본)와 RDS `ml`(복사본)에 남고, 알림은 (굴뚝, 항목, 기준 시각)마다 한 번이다. 예측-실제 연결 뷰로 모델 성능을 나중에 확인한다. 추론 로직(`inference.py`)은 만들지 않는다.

## Technical Context

**Language/Version**: Python 3.12 (Lambda), Terraform 1.15.8 + AWS provider 6.x(lock), SQL(PostgreSQL 16)

**Primary Dependencies**: boto3, pandas(AWS SDK for pandas 관리형 레이어: 피처·저장 Lambda), C 규칙 패키지 레이어 `tms-smokestack-guard-rules`(PR #61 포함 버전), pg8000 레이어(012, 저장 Lambda). 새 외부 패키지 없음(규칙 파일을 JSON으로 둔 이유)

**Storage**: 새 결과 버킷 `smokestack-tms-inference-952900391026`(`gold/`·`state/`·`code/`), 원본 버킷 `tms_cleansys/` 읽기만, E의 학습 버킷 `model.tar.gz` 읽기만(SageMaker), RDS `ml` 스키마

**Testing**: pytest(가짜 S3·가짜 엔드포인트 응답·규칙 파일), 수동 실행(quickstart §3), Athena 대조(§5)

**Target Platform**: AWS ap-northeast-2. 저장 Lambda만 VPC app 서브넷

**Project Type**: 인프라 스택 + Lambda 모듈 5개 + 규칙 파일 + DB 마이그레이션 1개

**Performance Goals**: 새 데이터 없음 1분 안, 저장까지 5분 안(SC-002). 전국 판정 대상 약 1,000행

**Constraints**: 단계 사이 페이로드 256KB → S3 경로로만. 서버리스 요청 4MB·60초 → 500행씩. 추론 코드가 없으면 엔드포인트를 만들 수 없음

**Scale/Scope**: Lambda 5, 상태 머신 1, 예약 1, 버킷 1, SNS 1, 알람 1, (후속) 엔드포인트 최대 4

## Constitution Check

| 원칙 | 판정 | 근거 |
|---|---|---|
| I. 수집 연속성 | 통과 | 원본은 읽기만. 수집 스케줄·원본 버킷 무관. 원본 버킷에 쓰기·삭제 권한 없음 |
| II. 비밀값 비공개 | 통과 | RDS는 IAM 인증. 알림 메일은 `TF_VAR_alert_email`(sensitive). 로그에 원문·피처 값 없음 |
| III. 코드로, 적용은 사람 | 통과 | 버킷 포함 전부 Terraform. 마이그레이션·apply·추론 코드 업로드는 사람. 권한 표 아래 |
| IV. 데이터 계약 우선 | 통과 | 피처는 C의 함수 그대로(+ #61 칼럼 하나 수정, C 리뷰). A↔E 엔드포인트 약속은 `contracts/inference-endpoint.md`. 판정 규칙 형식은 data-model §3. RDS `ml`은 D에 읽기 권한으로 알림 |
| V. 정직한 비교 | 통과(기록) | 규칙은 버전 파일(`rules.json`, 원칙의 `rules.yaml` 역할), 판정마다 규칙 버전·모델 버전을 남겨 같은 조건 비교가 가능. 흐름 확인용 모델은 채택이 아님 |
| VI. 설명 가능한 결과 | 통과 | 판정마다 맞은 규칙 이름·쓴 값·규칙·모델 버전, 설명(SHAP), 예측-실제 연결 뷰 |
| 운영: 비용 | 기록 | 꺼 둔 동안 ≈ $0, 켠 뒤 월 수 달러(research R9). 인터페이스 엔드포인트·NAT 추가 없음 |
| 운영: 외부 패키지 | 기록 | 새 패키지 없음 |

재점검(설계 뒤): 위반 없음.

### IAM 권한 (최소)

| 주체 | 권한 | 범위 | 이유 |
|---|---|---|---|
| `tms-lambda-inference-precheck` | `s3:GetObject` | 원본 `tms_cleansys/_state/latest.json`, 결과 `state/latest.json` | 새 데이터 비교 |
| | `s3:ListBucket` | 결과 버킷 prefix `state/` | 상태 파일 없을 때 404 |
| `tms-lambda-inference-features` | `s3:ListBucket`(prefix `tms_cleansys/*`), `s3:GetObject` | 원본 `tms_cleansys/*` | Bronze 읽기 |
| | `s3:PutObject` | 결과 `gold/features/*` | 판정 대상 파일 |
| `tms-lambda-inference-invoke` | `s3:GetObject` | `gold/features/*` | 피처 읽기 |
| | `s3:PutObject` | `gold/predictions/*` | 응답 보관 |
| | `sagemaker:InvokeEndpoint` | `endpoint/tms-inference-*` | 활성 슬롯 호출 |
| `tms-lambda-inference-decide` | `s3:GetObject` | `gold/features/*`, `gold/predictions/*` | 판정 입력 |
| | `s3:PutObject` | `gold/decisions/*` | 판정 결과 |
| `tms-lambda-inference-save` | VPC 실행 관리형 정책, `s3:GetObject` | `gold/decisions/*`, `gold/predictions/*` | 저장 입력 |
| | `rds-db:connect` | `dbuser:*/tms_inference` | `ml` 저장 |
| `tms-sfn-inference` | `lambda:InvokeFunction` | 5개 함수 | |
| | `rds:DescribeDBInstances` | `tms-db` | RDS 꺼짐 확인(012와 같음) |
| | `s3:PutObject` | 결과 `state/latest.json` | 마지막 성공 기록 |
| | `sns:Publish` | 단계 변경 토픽, 운영 토픽 | 알림·실패 |
| `tms-scheduler-inference` | `states:StartExecution` | 상태 머신 | |
| `tms-sagemaker-inference` (후속, 슬롯 활성 시) | `s3:GetObject` | 슬롯 모델 경로들, 결과 `code/*` | 모델·코드 받기 |
| | `ecr:GetAuthorizationToken`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer` | sklearn 이미지 | 컨테이너 받기 |
| | `logs:CreateLogStream`·`PutLogEvents` | `/aws/sagemaker/Endpoints/tms-inference-*` | 엔드포인트 로그 |

## Project Structure

### Documentation (this feature)

```text
specs/a-platform/019-inference-pipeline/
├── spec.md
├── plan.md
├── research.md          # R0 멘토 자료 비교, R1~R13
├── data-model.md        # 슬롯, 결과 버킷, 규칙 파일, RDS 표·뷰, 단계 비교, 상태 머신 입출력
├── quickstart.md
├── contracts/
│   └── inference-endpoint.md   # A ↔ E: 요청·응답 (숫자만, 판정은 규칙 파일)
└── tasks.md
```

### Source Code (repository root)

```text
infra/stacks/tms-inference/          # 새 스택
├── backend.tf  versions.tf  variables.tf  outputs.tf
├── main.tf             # 공통 data, Lambda 5개 + 역할 + 로그 그룹
├── storage.tf          # 결과 버킷(퍼블릭 차단, 버전 관리, 암호화, gold/features/ 90일)
├── sagemaker.tf        # 실행 역할, 활성 슬롯별 모델·서버리스 설정·엔드포인트·로그 그룹
└── state_machine.tf    # 상태 머신, 예약(DISABLED), 단계 변경 SNS, 실패 알람

infra/stacks/tms-log-search/variables.tf   # pipeline_log_groups(5)·state_machines 추가

services/tms-inference/              # 새 서비스 폴더 (A, 리뷰 E)
├── README.md   pyproject.toml   rules.json
├── common.py   precheck.py   features.py   invoke.py   decide.py   save.py
└── tests/

services/dashboard-load/migrations/009_ml.sql   # 스키마 ml, 표 5개, 뷰, tms_inference
src/smokestack_guard/silver/ml_ready_inference.py  # partial_history_usable 제외 (R10, C 리뷰)
AGENTS.md, .github/CODEOWNERS
```

- 피처 Lambda zip에는 `services/dashboard-load/load.py`와 `services/tms-silver/ktms_pipeline.py`를, 저장 Lambda zip에는 `services/dashboard-load/db.py`·`certs/`를 함께 넣는다. 복사본을 저장소에 두지 않는다.
- 판정 Lambda zip에는 `rules.json`을 넣는다. 규칙을 바꾸면 코드 해시가 바뀌어 apply로 배포된다.
- 추론 코드(`inference.py`)는 저장소에 만들지 않는다(E의 범위).

**Structure Decision**: 대시보드 적재(012)와 같은 구조(상태 머신이 RDS 확인과 SNS를 맡고 Lambda는 일만)를 따른다. 스택 이름은 하는 일 기준 `tms-inference`.

## 상태 머신 흐름

```
Precheck ─ has_new? ─ 아니오 → Succeed(no_new_data)
   │ 예
Features ─ n_targets = 0? → Commit → Succeed
   │
Invoke   (활성 슬롯 없음 → skipped_no_model)
   │
Decide   (규칙 파일 → gold/decisions/)
   │
CheckDb ─ 꺼짐/준비 안 됨 → Commit → Succeed(rds_off)
   │
Save ─ changed 있음? → NotifyStage(SNS 단계 변경 토픽)
   │
Commit (aws-sdk:s3:putObject state/latest.json) → Succeed
(어느 Task든 재시도 뒤 실패 → NotifyFailure(운영 토픽) → Fail)
```

## 적용 순서 (사람)

| 단계 | 바뀌는 것 | 영향 |
|---|---|---|
| ① `migrate` | RDS `ml` 스키마·계정·뷰 | 기존 표 무관 |
| ② `tms-inference` apply | 버킷, Lambda 5, 상태 머신, 예약(꺼짐), SNS, 알람. SageMaker 0 | 없음 |
| ③ 수동 실행 | `gold/`, `ml.*` | 없음 |
| ④ `tms-log-search` apply | 구독 필터 5개, 상태 머신 규칙 | 로그 양 소폭 증가 |
| 후속 | 추론 코드·슬롯 채움 → 엔드포인트, E의 모델 규칙 → `rules.json` | 쓴 만큼 과금 |

의존: 피처 Lambda는 C 규칙 레이어가 #61·R10 수정을 포함한 새 버전이어야 AWS에서 동작한다(`tms-silver` apply). 다른 Lambda·스택·마이그레이션은 기다리지 않는다.

## Complexity Tracking

없음.
