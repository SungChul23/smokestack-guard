# Implementation Plan: 팀 운영 현황판 (역할별 미션 KPI)

**Branch**: `106-a-팀-운영-현황판-aws-quick-sight로-역할별-미션-지표수집계약모델에이전트플랫폼-020` | **Date**: 2026-12-02 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/a-platform/020-team-ops-dashboard/spec.md`

## Summary

팀이 매일 보는 운영 현황판을 AWS Quick Sight로 만든다. **MVP(PoC)는 역할 5개 탭 전부**다: 모델(E), 플랫폼·비용(A), 수집(B), 데이터 계약(C), 에이전트(D). 데이터셋은 모두 **SPICE**로 가져온다.

- **계산은 DB 뷰 5개**(`011_ops_views.sql`)에 둔다. Quick은 그 뷰를 SPICE로 가져와(증분 30분) 그린다. 그래서 숫자가 SQL 기준선과 한 건도 다르지 않다(SC-001).
- **연결**: Quick → 비공개 RDS는 VPC 연결(서브넷 db-a·db-c, 보안 그룹 `tms-quick`)로 한다. 인증은 IAM이 안 되므로 **비밀번호 계정 `tms_ops_reader` + Secrets Manager 비밀**(값은 사람이 넣음)로 한다.
- **코드 범위**: 데이터 연결·데이터셋·갱신은 새 Terraform 스택 `tms-ops-dashboard`, 보안 그룹은 `tms-network`. 대시보드 화면은 `services/ops-dashboard/definition/`의 정의 코드(Quick Definition JSON)로 만들고 사람이 배포한다(research R13, 처음에는 콘솔로 정했다가 바꿈).
- **수집·계약·에이전트·비용**: 원본이 S3 여러 줄 JSON·서버 로그(14일)·비용 탐색기로 흩어져 있다. 그래서 VPC 밖 수집 Lambda `tms-ops-collect`(기존 모듈 `scheduled-collector`)가 매일 10:00 KST에 요약을 한 줄 JSON으로 현황판 버킷에 쓰고, Quick은 **Athena**(Glue `tms_ops`)로 읽는다(research R7·R8·R12). 원본 버킷은 읽기만 한다.

## Technical Context

**Language/Version**: SQL(PostgreSQL 16, RDS `tms-db`), Python 3.12(수집 Lambda, 표준 라이브러리 + boto3), Terraform `~> 1.15.0` · AWS provider `~> 6.0`(lock 6.74.0에 QuickSight 리소스 확인), 마이그레이션 실행기 Python 3.12(`services/dashboard-load`, 기존)

**Primary Dependencies**: AWS Quick(Quick Sight) Enterprise, Secrets Manager, VPC(기존 `tms-vpc`), RDS PostgreSQL(기존), 019 `ml.*`, 012 `obs.measurement_30m`. 새 외부 패키지 없음

**Storage**: RDS 뷰(새 테이블 없음). 새 S3 버킷 `smokestack-tms-ops-952900391026`(요약 JSONL, 하루 수 KB) + Glue DB `tms_ops` 테이블 4개 + Athena 작업 그룹 `tms-ops`. Quick SPICE(용량 리전 ap-northeast-2), 수 MB

**Testing**: `services/dashboard-load/tests`의 로컬 PostgreSQL 시험(`TEST_PG_*`)에 뷰 시험 추가: 12-01 두 회차를 줄인 가짜 행으로 tp·fn·fp·unscored·커버리지 이유·사례 유형을 검증. 수집 Lambda는 `services/ops-collect/tests`(pytest, 가짜 S3·Logs·비용 탐색기 응답)로 여러 줄 JSON 변환·멱등·실패 분리를 검증. `terraform fmt`·`validate`. 실제 대조는 quickstart §2 기준선 SQL

**Target Platform**: AWS ap-northeast-2, Quick 콘솔(웹)

**Project Type**: 인프라 + DB 뷰 + BI 설정 (앱 코드 없음)

**Performance Goals**: 모델·플랫폼은 새 실행이 40분 안에 반영(SC-004: 증분 30분 + 예약 지연 10분). 수집·계약·에이전트·비용은 매일 11:00 KST까지 전날분 반영. 증분 갱신은 최근 2일(약 40만 판정 행)만 집계

**Constraints**:
- 현황판은 읽기만 한다(FR-050). DB 계정은 뷰 SELECT + 읽기 전용 트랜잭션(SC-003)
- 비밀번호는 코드·상태 파일·문서·로그에 남기지 않는다(원칙 II)
- 수집·추론 파이프라인에 영향 없음(SC-007, 원칙 I)
- RDS가 꺼질 수 있다(`rds_enabled`). SPICE가 마지막 값을 유지한다

**Scale/Scope**: 사용자 1명(체험)에서 최대 7명(팀 5 + 멘토 + 여유). 판정 하루 약 20만 행 → 뷰 출력 하루 수백 행

## Constitution Check

*GATE: Phase 0 전, Phase 1 뒤 다시 점검.*

| 원칙 | 판단 | 근거 |
|---|---|---|
| I. 수집 연속성 | ✅ | 수집 스케줄·원본을 건드리지 않는다. 수집 Lambda는 원본 버킷 두 prefix를 **읽기만** 하고, 쓰기는 새 현황판 버킷에만 한다 |
| II. 비밀값 비공개 | ⚠️ 예외 | 비밀번호는 사람이 넣고 코드는 이름만 쓴다(뜻은 지킴). 다만 저장 위치가 **SSM이 아니라 Secrets Manager**다. Quick이 SSM을 읽지 못한다 → Complexity Tracking |
| III. 코드로 만들고 적용은 사람 | ⚠️ 부분 예외 | 네트워크·연결·데이터셋·갱신·DB 계정은 코드다. **대시보드 화면, Quick의 Secrets Manager 허용, 계정 구독은 콘솔**이다. 화면은 자산 묶음으로 저장소에 백업한다 → Complexity Tracking. AI는 `plan`·`validate`까지 한다 |
| III. 최소 권한 | ✅ | 아래 권한 표 |
| IV. 데이터 계약 우선 | ✅ | `contracts/ops-datasets.md`가 뷰 칸 약속이다. 019 `ml.*` 계약은 읽기만 하고 바꾸지 않는다. 정답 정의는 019 뷰를 그대로 쓴다 |
| V. 같은 조건의 정직한 비교 | ✅ | 모든 모델을 같은 정답(+30·+60분 ≥ 90)과 같은 채점식으로 센다. 기간 지표는 합계로 계산한다(평균의 평균 금지). 분모 0은 "계산 불가" |
| VI. 설명 가능한 결과 | ✅ | 숫자는 뷰 한 곳에서 나오고 기준선 SQL(quickstart §2)과 대조한다. 사례 표에 근거(비율·확률·실제)를 같이 보인다 |
| 운영 제약: 루트 금지 | ⚠️ 예외 | Quick 구독·관리자가 루트(사용자 결정). Terraform 권한 주체는 변수로 받아 나중에 바꾼다 → Complexity Tracking |
| 운영 제약: 비용 한 줄 | ✅ | 아래 비용 |

**부여 권한**

| 주체 | 권한 | 범위 | 이유 |
|---|---|---|---|
| VPC 연결 실행 역할 `tms-quick-vpc` (신뢰: `quicksight.amazonaws.com`) | `ec2:DescribeSecurityGroups`, `ec2:DescribeSubnets` | `*` (Describe는 리소스 지정 불가) | 서브넷·SG 확인 |
| 같음 | `ec2:CreateNetworkInterface`, `ec2:DeleteNetworkInterface`, `ec2:ModifyNetworkInterfaceAttribute` | `*` (구현 때 문서 예시 그대로 둠. 좁혔다 연결 생성이 실패하면 원인 찾기가 어렵다. 인터페이스는 지정한 서브넷·보안 그룹에만 생김) | QNI 만들기 |
| `aws-quicksight-secretsmanager-role-v0` (Quick이 만듦, 콘솔) | `secretsmanager:GetSecretValue` | 비밀 1개 | 데이터 소스 인증 |
| DB `tms_ops_reader` | `USAGE ON SCHEMA ml`, 뷰 5개 `SELECT` | — | 현황판 읽기 |
| 수집 Lambda `tms-ops-collect` | `s3:GetObject`, `s3:ListBucket`(prefix 조건) | 원본 버킷 `reports/missing_rate/*`, `silver2/_runs/*`만 | B·C 기록 읽기(쓰기 없음, 원칙 I) |
| 같음 | `s3:PutObject` | 현황판 버킷 `ops/*` | 요약 쓰기 |
| 같음 | `logs:StartQuery`, `logs:GetQueryResults` | 로그 그룹 `/tms/app/agent` | D 활동 요약 |
| 같음 | `ce:GetCostAndUsage` | `*` (리소스 지정 불가) | 비용 요약 |
| Quick Athena 역할 `tms-quick-athena` (신뢰 `quicksight.amazonaws.com`) | `athena:StartQueryExecution`·`GetQueryExecution`·`GetQueryResults`·`GetWorkGroup` / `glue:GetDatabase`·`GetTable`·`GetTables`·`GetPartitions` / `s3:GetObject`·`ListBucket` / `s3:PutObject`·`GetBucketLocation` | 작업 그룹 `tms-ops` / DB `tms_ops` / 현황판 버킷 `ops/*` / `athena-results/*` | Athena 데이터셋 읽기 |
| 보안 그룹 | quick→db TCP 5432 / db←quick 5432 / quick←db 모든 TCP | `tms-quick` ↔ `tms-db` | 문서 규칙(QNI 상태 비저장) |

**비용**: Quick Enterprise 체험 30일은 무료(25명). 체험 뒤 사용자당 월 $40 + 계정당 월 $250. 1명이면 약 $290, 팀 5명 + 멘토면 약 $490이다. **가장 큰 비용이라 체험 종료 전에 결정한다.** 그 밖은 Secrets Manager 비밀 1개 월 $0.40, SPICE 수 MB(GB당 월 $0.38, 사실상 0), 수집 Lambda 하루 1번·비용 탐색기 하루 $0.01·Logs Insights·Athena·S3 스캔은 KB~MB라 사실상 0이고, VPC 연결·인터페이스는 요금 페이지에 따로 없다. RDS 부하는 증분 집계 30분마다다.

## Project Structure

### Documentation (this feature)

```text
specs/a-platform/020-team-ops-dashboard/
├── spec.md
├── plan.md               # 이 파일
├── research.md           # R1~R11
├── data-model.md         # 뷰 5개, 계정, Athena 테이블 4개
├── quickstart.md         # 적용 순서·기준선 SQL·읽기 전용 확인
├── contracts/
│   └── ops-datasets.md   # 뷰 ↔ Quick 데이터셋 약속
├── checklists/requirements.md
└── tasks.md              # /speckit-tasks
```

### Source Code (repository root)

```text
infra/stacks/
├── tms-network/security_groups.tf      # 보안 그룹 tms-quick + 규칙 3개 추가
└── tms-ops-dashboard/                  # 새 스택
    ├── backend.tf                      # key = stacks/tms-ops-dashboard/terraform.tfstate
    ├── versions.tf                     # default_tags stack = tms-ops-dashboard
    ├── variables.tf                    # quick_admin_user_name, data_source_enabled, refresh_interval …
    ├── network.tf                      # VPC 연결 실행 역할 + aws_quicksight_vpc_connection
    ├── secret.tf                       # aws_secretsmanager_secret (값 없음)
    ├── data_source.tf                  # aws_quicksight_data_source (RDS, secret_arn, VPC 연결)  [data_source_enabled]
    ├── data_sets.tf                    # aws_quicksight_data_set ×5 (뷰, SPICE) + aws_quicksight_refresh_schedule ×5
    ├── collect.tf                      # 현황판 버킷 + module scheduled-collector (tms-ops-collect, 매일 10:00 KST)
    ├── athena.tf                       # Glue DB tms_ops + 테이블 4개(JSON, dt 프로젝션) + 작업 그룹 tms-ops + Quick Athena 역할·데이터 소스
    ├── athena_data_sets.tf             # aws_quicksight_data_set ×4 (Athena, SPICE) + 매일 갱신
    └── outputs.tf

services/
├── dashboard-load/
│   ├── migrations/011_ops_views.sql    # tms_ops_reader + ml.v_ops_* 뷰 5개 + 권한
│   └── tests/test_ops_views.py         # 로컬 PostgreSQL 시험
├── ops-collect/                        # 수집 Lambda (B·C·D·비용 요약 → JSONL)
│   ├── handler.py                      # 진입점: 날짜(들)에 대해 네 가지 요약, 하나 실패해도 나머지 진행
│   ├── summarize.py                    # 여러 줄 JSON → 칸 고르기, Logs Insights·비용 탐색기 응답 → 행
│   └── tests/                          # 가짜 응답으로 변환·멱등·실패 분리
└── ops-dashboard/                      # 하는 일 기준 이름
    ├── README.md                       # 적용 순서, 비밀번호 넣기, 콘솔 단계, 백업
    ├── baseline.sql                    # quickstart §2 기준선 SQL
    └── bundle/                         # 대시보드 자산 묶음 백업(QUICKSIGHT_JSON)
```

**Structure Decision**:
- 보안 그룹은 모든 SG를 관리하는 `tms-network`에 둔다(`loader` 선례).
- Quick 리소스는 독립 apply 단위인 새 스택 `tms-ops-dashboard`에 둔다.
- 뷰는 RDS 스키마를 관리하는 012 마이그레이션 흐름(`services/dashboard-load/migrations`)에 번호 011로 둔다.
- 수집 Lambda는 수집기·누락률 리포트와 같은 모듈(`scheduled-collector`)을 쓰고 코드는 `services/ops-collect/`에 둔다.
- 사람이 쓰는 문서·기준선·백업은 `services/ops-dashboard/`에 둔다.
- `CODEOWNERS`와 AGENTS.md 저장소 구조(스택·서비스·S3 버킷 절)에 새 폴더 세 곳과 새 버킷을 더한다.

## Phase 0: Research (완료)

[research.md](./research.md): R1 도구 범위(Quick Sight만, 서울은 에이전트 기능 없음) · R2 계정 상태 · R3 인증(IAM 불가 → 비밀번호 + Secrets Manager) · R4 VPC 연결 · R5 DB 뷰 집계 · R6 SPICE 증분 30분 · R7 수집·계약은 JSONL 재작성 + Athena · R8 에이전트는 Logs Insights, 비용은 비용 탐색기 · R9 실행 성공률 · R10 코드 범위·단계 변수 · R11 루트 · R12 수집 Lambda.

## Phase 1: Design (완료)

- [data-model.md](./data-model.md): 뷰 5개 칸·정의, 계정, Athena 테이블 4개(수집·계약·에이전트·비용)
- [contracts/ops-datasets.md](./contracts/ops-datasets.md): 연결, RDS 데이터셋 5개 + Athena 데이터셋 4개, 칸 형식, 고정 문자열, KPI 목표
- [quickstart.md](./quickstart.md): 적용 순서 8단계, 기준선 SQL, 현황판·읽기 전용 확인, 백업, 운영

**설계 뒤 Constitution 재점검**: Phase 0의 판단과 같다. 새 위반은 없다. 예외 세 가지(II 저장 위치, III 콘솔 범위, 루트)는 아래에 적었다.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| 원칙 II: 비밀번호를 SSM이 아니라 **Secrets Manager**에 둠 | Quick 데이터 소스는 Secrets Manager 비밀이나 평문 자격 증명만 받는다. RDS PostgreSQL은 IAM 인증을 받지 않는다(research R3). 사람이 값을 넣고 코드는 이름만 쓰는 원칙의 뜻은 지킨다. Secrets Manager는 RDS 관리자 비밀에서 이미 쓰고 있다 | `credential_pair`로 Terraform에 넣기: 상태 파일에 평문. 콘솔에서 비밀번호 직접 입력: 재현 불가, 원칙 III 위반 |
| 원칙 II 관련: IAM 전용 DB 계정 방침(012 R4)의 예외로 **비밀번호 계정** | 같은 이유(IAM 인증 미지원). 위험은 뷰 SELECT·읽기 전용 트랜잭션·연결 수 제한·보안 그룹(QNI만)으로 줄인다 | 없음(Quick이 다른 인증을 받지 않음) |
| 원칙 III: 대시보드 화면·Secrets Manager 허용을 **콘솔**에서 | 화면 정의 JSON은 매우 길고 시각 작업이다. Secrets Manager 허용은 콘솔 기능이다. 화면은 자산 묶음(`QUICKSIGHT_JSON`, 다시 가져오기 가능)으로 저장소에 백업한다 | `aws_quicksight_dashboard` definition을 Terraform으로: 차트마다 수백 줄, 콘솔 편집과 계속 어긋남 |
| 운영 제약: **루트**로 Quick 구독·관리 | 사용자 결정(2026-12-02). 권한 주체를 변수로 받아, 팀원 초대(US5) 때 IAM 관리자로 바꾼다(research R11) | IAM 사용자로 먼저 정리: 사용자가 나중에 하기로 함 |
