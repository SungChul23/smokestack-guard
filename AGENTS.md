# AGENTS.md — smokestack-guard 팀 공통 규칙

이 파일은 이 저장소에서 작업하는 모든 사람과 AI 에이전트(Claude Code, Codex 등)가 따르는 규칙이다.
Claude Code는 `.claude/CLAUDE.md`를 통해, Codex는 이 파일을 직접 읽는다. **규칙은 이 파일에서만 고친다.**
답변과 문서는 한국어로 작성한다.

## 프로젝트 개요

- 굴뚝 TMS 데이터 파이프라인 및 AI 사전 경고 시스템 (부트캠프 기업연계 최종 프로젝트, 팀 5명)
- 한국환경공단 굴뚝자동측정기기(CleanSYS) 공개 API를 주기적으로 수집해 원본을 S3에 보존한다.
- **놓친 데이터는 다시 받을 수 없다.** 공개 API에 과거 조회 기능이 없으므로 수집 공백을 만드는 변경은 가장 위험한 변경이다.
- 프로젝트 원칙은 `.specify/memory/constitution.md`에 있다. 이 파일의 규칙과 원칙이 충돌하면 원칙이 우선한다.

## 팀 역할

| 담당 | GitHub | 역할 | 한 줄 미션 | 부담당 | spec 폴더 | spec 번호 대역 |
|---|---|---|---|---|---|---|
| A | `SungChul23` | 플랫폼·AWS·통합 | 모두가 같은 환경에서, AWS든 대체 경로든 끊김 없이 돌게 한다 | B | `specs/a-platform/` | 001–100 |
| B | `olchangiagi` | 수집·Bronze (+Kafka) | 놓친 데이터는 다시 못 받는다 — 누락을 1% 이하로 | C | `specs/b-collection/` | 101–200 |
| C | `gjfeel4512` | 데이터 계약·Silver·Iceberg | 모두가 같은 약속(계약)으로 데이터를 읽고 쓰게 한다 | A | `specs/c-contract/` | 201–300 |
| D | `jaeyan42` | 분석·화면·RAG | 결과를 보이게, 설명되게 한다 | E | `specs/d-analytics/` | 301–400 |
| E | `doeun-1202` | 판정·AI 경고·MLOps | 규칙과 모델을 같은 조건에서 정직하게 비교한다 | D | `specs/e-ml/` | 401–500 |

- 담당 폴더별 리뷰어는 `.github/CODEOWNERS`에 있다. 새 작업 폴더를 만들면 담당자가 그 파일에 한 줄 추가한다.

## Spec Kit 작업 절차

이 저장소는 [Spec Kit](https://github.com/github/spec-kit) `v1.2.5`를 쓴다. 설치는 A가 한 번 했고, 팀원은 `git pull`만 하면 된다.

| 단계 | Claude Code | Codex | 결과 |
|---|---|---|---|
| 무엇을·왜 | `/speckit-specify` | `$speckit-specify` | `specs/<역할 폴더>/NNN-이름/spec.md` |
| (선택) 모호한 점 정리 | `/speckit-clarify` | `$speckit-clarify` | spec.md 보강 |
| 어떻게 | `/speckit-plan` | `$speckit-plan` | `plan.md` (+ 원칙 점검) |
| 작업 목록 | `/speckit-tasks` | `$speckit-tasks` | `tasks.md` |
| 구현 | `/speckit-implement` | `$speckit-implement` | 코드 |

- **언제 쓰나:** 새 기능, 새 스택, 데이터 계약 변경처럼 리뷰가 필요한 작업. 오타·설정값·작은 버그 수정은 spec 없이 바로 한다.
- **spec은 자기 역할 폴더에, 번호는 자기 대역에서만 쓴다.** `specify`를 실행할 때 AI 에이전트는 담당의 역할 폴더(위 팀 역할 표)에서 가장 큰 번호를 찾아 다음 번호로 `SPECIFY_FEATURE_DIRECTORY=specs/<역할 폴더>/<번호>-<짧은-이름>`을 지정한다. (예: E의 다음 spec → `specs/e-ml/404-...`) 기본 동작(`specs/` 바로 아래에 저장소 전체 최대 번호 + 1)을 쓰지 않는다. 담당을 모르면 먼저 사용자에게 묻는다.
- **브랜치는 사람이 만든다.** Spec Kit의 git 확장은 설치하지 않았다. spec 폴더와 브랜치는 서로 독립이며, 브랜치는 PR 단위로 아래 Git 규칙대로 이슈에서 만든다. 작은 spec 여러 개를 한 브랜치에 넣어도 된다.
- **PR에는 spec·plan·tasks와 코드를 함께 올린다.** 리뷰어는 `spec.md`부터 읽는다.
- `/speckit-implement`를 포함한 모든 Spec Kit 명령은 이 파일의 금지 사항을 그대로 따른다. (예: `terraform apply` 금지)
- `.specify/feature.json`(지금 작업 중인 spec 표시)은 각자 로컬 상태라 커밋하지 않는다(`.gitignore`). 브랜치마다 값이 달라 머지 때마다 충돌했다.
- **Spec Kit이 설치한 파일은 직접 고치지 않는다:** `.specify/scripts/`, `.specify/templates/`, `.specify/workflows/`, `.specify/integrations/`, `.claude/skills/speckit-*`, `.agents/skills/speckit-*`. 업그레이드하면 덮어써진다. 바꿔야 하면 A에게 요청한다.
- Spec Kit 스크립트는 `python3`로 실행된다 (Python 3.11 이상). Windows에서 Codex를 쓰면 WSL 안에서 실행하거나 `python3` 명령이 동작하는지 먼저 확인한다.

## AWS 환경

- 팀 계정: `952900391026` / 리전: `ap-northeast-2` (서울)
- 루트 사용자로 작업하지 않는다. 모든 작업은 IAM 사용자/역할 기준이다.
- 계정 ID, 리전, 버킷 이름은 비밀이 아니다. API 키·액세스 키·비밀번호는 비밀이다.

## 저장소 구조

```
AGENTS.md                 # 팀 공통 규칙 (이 파일)
.specify/                 # Spec Kit: 원칙(memory/constitution.md), 양식, 스크립트
specs/                    # 기능별 spec·plan·tasks. 역할 폴더(a-platform … e-ml) 아래에 둔다
infra/
├── bootstrap/            # Terraform 상태용 S3 버킷 (로컬 상태, 최초 1회)
├── stacks/
│   ├── tms-collection/   # TMS 수집: 원본 버킷 + 수집 Lambda + 누락률 리포트 Lambda + 스케줄 + 알림
│   ├── tms-eda/          # TW CEMS Athena EDA: EDA 버킷 + Glue Job·크롤러 + Athena 워크그룹
│   ├── tms-silver/       # TW CEMS Silver + K-TMS Silver·ML-ready(Iceberg, 매일, 실측·합성): Glue Job + 역할 + 카탈로그 + 상태 머신·스케줄 + 계약 검사 Lambda
│   ├── tms-synthetic/    # 학습용 합성 K-TMS 적재: 30분 예약 실행 + Lambda + 실패 보관함(SQS) + 알람
│   ├── tms-foundation/   # 서비스: Route 53 영역, GitHub OIDC, 비용 알림
│   ├── tms-network/      # 서비스: VPC, 서브넷, NAT, 보안그룹
│   ├── tms-agent-guard/  # 에이전트 가드레일(Bedrock Guardrails, 2차 검사) + 버전 + SSM 설정 3개 + 서버 ApplyGuardrail 권한 + 팀원 로컬 시험 그룹 (017)
│   ├── tms-serving/      # 서비스: 인증서, CloudFront + S3 화면, Cognito
│   ├── tms-database/     # 서비스: RDS PostgreSQL + 배스천
│   ├── tms-app/          # 서비스: ECR, 서버 ASG, ALB, 배포 역할
│   ├── tms-dashboard-load/  # 대시보드용 K-TMS 관측 RDS 적재: 30분·매일 예약 실행 + 상태 머신 + VPC Lambda (012)
│   ├── tms-inference/    # 추론 파이프라인 틀: 결과 버킷 + 30분 예약(처음 꺼짐) + 상태 머신 + Lambda 5개(확인·피처·호출·판정·저장) + 슬롯별 SageMaker 서버리스(코드·슬롯 있을 때만) + 단계 변경 SNS (019)
│   ├── tms-log-search/   # 서비스 로그 수집·분석: OpenSearch 도메인 + 라우터 Lambda + Firehose 3개 + 구독 필터 + 실패분 버킷 (014)
│   ├── tms-ops-dashboard/ # 팀 운영 현황판(Quick Sight): VPC 연결 + 읽기 전용 DB 비밀(값은 사람) + RDS·Athena 데이터 소스 + 데이터셋·SPICE 갱신 + 요약 수집 Lambda(매일) + 현황판 버킷·Glue tms_ops (020)
│   ├── tms-rag/          # RAG 근거 문서: 문서 버킷 + Bedrock 지식 기반·데이터 소스(벡터는 tms-logs의 rag-docs) + 서비스 역할 + 에이전트 서버 Retrieve 권한 + 팀원 로컬 검색 그룹 (016)
│   └── tms-smoke-live/   # 연기 라이브 시연(B 105): 카메라마다 IVS 비공개 채널(3대)·재생 공개 키 하나 + 기록 버킷 + 작업자 IAM 사용자 + 서버 역할 추가 정책 + API 설정값(/tms/app/config/smoke-live-*) + IVS 예산 (022). 경고 메일(B 106): S3 알림 → SQS(+DLQ) → Lambda → SNS 이메일 + 알람 2개 (#149)
└── modules/
    ├── raw-archive/          # 원본 보존 버킷
    └── scheduled-collector/  # 주기 실행 함수 (Lambda + 역할 + 스케줄 + 로그 + 알람), 수집기·누락률 리포트가 함께 사용
services/
├── tms-collector/        # 수집 Lambda 코드 (Python, 외부 패키지 없음)
├── tms-missing-rate/     # 전날 슬롯 누락률 리포트 Lambda 코드
├── tms-eda/              # JSONL → Parquet 변환 Glue 스크립트 + 백필 명령
├── tms-silver/           # Silver Glue 진입 스크립트 + 계약 검사 Lambda + 일괄 실행 명령 (TW CEMS, K-TMS)
├── agent-guard/          # 가드레일 응답 해석 규칙(guard_result, 에이전트도 같은 규칙) + 시험 문장·시험 도구 (A, 017)
├── dashboard-{api,agent}/  # 대시보드 API·에이전트 서버 (D). API 중 AI 예측 `app/forecasts.py`는 A(021). 화면은 별도 저장소 SungChul23/smokestack-guard-web-v3(#94, 12-07 v2에서 옮김)
├── dashboard-load/       # 관측 RDS 적재 Lambda + DB 마이그레이션 SQL + 사람 명령(migrate·load-ref·backfill) (A, 012). 관측 물질 7개(023)
├── tms-inference/        # 추론 흐름 Lambda 5개(확인·피처·호출·판정·저장) + 판정 규칙 rules.json(내용은 E). 피처는 012 읽기 + C 규칙 그대로, 추론 로직(inference.py)은 E (A, 019)
├── log-search/           # 로그 라우터 Lambda + OpenSearch 설정 정의·스크립트 + Dashboards 저장 객체 (A, 014)
├── ops-collect/          # 현황판 요약 수집 Lambda: 수집 누락률·Silver/계약 실행 기록·에이전트 활동·비용 → 한 줄 JSON (A, 020)
├── ops-dashboard/        # 팀 운영 현황판 문서·기준선 SQL·대시보드 백업 (A, 020)
├── smoke-live-alert/     # 연기 라이브 경고 메일 Lambda: 경고 기록 → 메일(SNS), 중복은 alerts-sent/ 표시로 막음 (B 106, 인프라는 tms-smoke-live)
└── rag-docs/            # RAG 문서 원장 + PDF→md 변환·검사 + 메타데이터 + 검색 규칙(rag_query)·질문 도구·시험 질문 (A, 016)
k_tms_synthetic/          # 평가·시연용 합성 생성기 (B, specs/b-collection/102)
archive/                  # 쓰지 않는 참고용 코드(배포·CI 대상 아님). dashboard-web: 옮기기 전 화면(#94)
k_tms_synthetic_train/    # 학습용 합성 생성기 + AWS 적재 진입점 lambda_handler.py (B·A, 103·011)
```

- **폴더 이름은 기술명이 아니라 하는 일 기준으로 짓는다.** (`lambda/`, `s3/` 금지 → `tms-collection/`, `raw-archive/`)
- 스택 = 업무 단위로 독립 apply 되는 묶음. 모듈 = 재사용되는 역할 단위.

## S3 경로 규칙

원본 버킷 `smokestack-tms-raw-952900391026` 하나에 원본과 Silver를 경로로 나눠 둔다. EDA 버킷에는 Silver를 두지 않는다.

```
smokestack-tms-raw-952900391026/
├── tms_cleansys/                 # K-TMS 수집 원본 (수집 Lambda만 쓴다)
├── tms_synthetic_train_v2/       # 학습용 합성 K-TMS 원본, 생성기 v2 (합성 적재 Lambda만 쓴다). 실측과 같은 폴더 모양
│   ├── _manifest/YYYY-MM-DD.jsonl   # 에피소드 태그 (테이블 아님)
│   └── _ref_stats/<버전>.csv        # 참조 통계 (실제 굴뚝명 포함, 사람이 올림, 덮어쓰지 않음)
├── tms_synthetic_train/          # 합성 v1 원본 (2026-11-20 오전까지). 보존만, 쓰지 않음 (specs/a-platform/015-…)
├── bronze/<출처>/                # 원본 (예: bronze/tw_cems/historical/YYYY-MM.jsonl)
├── bronze2/<출처>/               # 다시 받은 원본 (예: bronze2/tw_cems/YYYY-MM.jsonl). bronze/는 그대로 둔다
├── silver/
│   ├── <테이블>/year=YYYY/month=MM/   # 예: tw_cems, tw_cems_ml_ready, ktms
│   └── _runs/<테이블>/YYYY-MM.json    # 월 실행 기록
├── silver2/                      # bronze2로 만든 Silver. TW CEMS 공식. 구조는 silver/와 같다
├── ref/sites/<버전>.csv           # D의 사업장 목록 (실제 사업장명·좌표 포함, 사람이 올림, 덮어쓰지 않음). RDS ref 표의 재료
└── ops/                          # Terraform이 올리는 운영 파일 (Glue 스크립트, 패키지)
```

- `bronze/`·`tms_cleansys/`에 쓰는 권한은 수집 주체만 가진다. `tms_synthetic_train_v2/`는 합성 적재 Lambda만 쓰고, 그 역할은 다른 원본 경로(v1 `tms_synthetic_train/` 포함)에 권한이 없다. 원본 버킷에 수명 주기 규칙을 두지 않는다.
- Silver 경로와 카탈로그 이름을 같게 한다: `silver/<테이블>/` = `tms_silver.<테이블>`, `silver2/<테이블>/` = `tms_silver2.<테이블>`.
- `bronze2/`·`silver2/`는 원본을 다시 받았을 때 기존 것을 덮어쓰지 않고 나란히 만드는 경로다.
- **TW CEMS의 공식 데이터는 `bronze2/tw_cems/` → `silver2/` (`tms_silver2.*`)다.** 학습·분석은 `tms_silver2.tw_cems`, `tms_silver2.tw_cems_ml_ready`를 쓴다.
  - `bronze/tw_cems/historical/`과 `silver/tw_cems*`(`tms_silver.tw_cems*`)은 중복 결함이 있는 옛 원본 기준이라 쓰지 않는다. 정리 전까지 보존만 한다. (`specs/a-platform/006-tw-cems-silver2-compare/`)
- 테이블 이름은 `<출처>[_<용도>]`다.
  - 출처: `tw_cems`(대만 CEMS), `ktms`(국내 CleanSYS), `ktms_synth`(학습용 합성 K-TMS). 출처가 다르면 같은 테이블에 섞지 않는다.
  - 합성은 학습 보강용이다. 검증·평가 데이터에는 넣지 않는다(`data_source = 'ktms_synth'`로 거른다). (`specs/a-platform/011-synthetic-train-s3-ingest/`)
  - 합성 Silver 표는 2026-11-20 생성기 v2 원본으로 10/30부터 다시 계산했다. v1은 같은 표의 이전 스냅샷과 v1 원본으로 남는다. 학습용 스냅샷은 매일 05:00 메일로 알린다 (`specs/a-platform/015-synthetic-v2-snapshot-notice/`)
  - 용도: 없으면 정제 테이블, `_ml_ready`는 피처·라벨 테이블.
  - DB 이름의 `tms`는 프로젝트 접두어다. 출처는 테이블 이름 맨 앞으로 구분한다.
- 파티션은 기본 `year=YYYY/month=MM`(출처의 현지 시각)이다. 다르게 하려면 그 테이블 계약에 적는다.
- `_`로 시작하는 폴더는 테이블이 아니다(실행 기록 등).
- 실행 역할마다 쓰기·삭제 권한을 자기 테이블 경로(`silver/<테이블>/*`, `silver/_runs/<테이블>/*`)에만 준다.
- Spark는 Silver를 카탈로그가 아니라 S3 경로로 읽는다. 카탈로그는 파티션 프로젝션을 쓰는 Athena용이다. (Iceberg 테이블 제외, 아래)
- **Iceberg 테이블은 예외다:** `tms_silver2.ktms`, `tms_silver2.ktms_ml_ready`(K-TMS, 매일 갱신), `tms_silver2.ktms_synth`, `tms_silver2.ktms_synth_ml_ready`(학습용 합성, 같은 잡·같은 형식).
  - 파티션은 테이블 형식의 숨은 날짜 파티션(KST 측정일)이고 `year=/month=` 폴더로 나타나지 않는다.
  - Spark·pandas·Athena 모두 S3 경로가 아니라 카탈로그로 읽는다. `data/`에는 지난 버전 파일도 남아 있어 직접 읽으면 행이 중복된다.
  - 테이블은 Terraform이 아니라 잡의 DDL이 만든다(Iceberg가 커밋마다 카탈로그 값을 바꾸기 때문).
  - 읽는 법과 버전 고정: `specs/a-platform/008-ktms-silver-pipeline/contracts/ktms-tables.md`
- **문서 버킷 `smokestack-tms-rag-952900391026`은 원본 버킷과 따로다.** RAG 근거 문서(로컬에서 변환·검사한 md)와 `<파일>.metadata.json`만 `laws/`·`handbook/`에 둔다(다른 파일은 문서로 색인된다). 버전 관리, 지난 버전 30일 뒤 삭제. 원본 PDF는 저장소·버킷에 두지 않는다 (`specs/a-platform/016-rag-knowledge-base/`)
- **로그 버킷 `smokestack-tms-logs-952900391026`은 원본 버킷과 따로다.** Firehose 전달 실패분만 두고 28일 뒤 지운다(버려도 되는 운영 데이터라 수명 주기 규칙을 둔다). 서비스 로그 원본은 CloudWatch Logs, 검색용 사본은 OpenSearch `tms-logs`(14일·활동 28일) (`specs/a-platform/014-log-opensearch/`)
- **현황판 버킷 `smokestack-tms-ops-952900391026`은 원본과 따로다.** 요약 수집 Lambda만 `ops/<테이블>/dt=YYYY-MM-DD/part.jsonl`에 쓰고 Quick·Athena(`tms_ops`)가 읽는다. 원본 버킷은 그 Lambda가 읽기만 한다. Athena 결과 `athena-results/`는 7일 뒤 삭제 (`specs/a-platform/020-team-ops-dashboard/`)
- **추론 결과 버킷 `smokestack-tms-inference-952900391026`은 원본·학습 버킷과 따로다.** `gold/features/`(판정 대상, 원본에서 다시 계산 가능해 90일 뒤 삭제), `gold/predictions/`(모델 응답)·`gold/decisions/`(최종 판정, 정본이라 지우지 않음), `state/`, `code/<버전>/`(E의 추론 코드, 덮어쓰지 않음). 최종 판정은 모델이 아니라 판정 단계가 규칙 파일로 한다. RDS `ml`은 복사본 (`specs/a-platform/019-inference-pipeline/`)
- **연기 라이브 기록 버킷 `smokestack-vision-live-952900391026`은 원본 버킷과 따로다.** `smoke-live/<camera>/` 아래 B의 계약 경로(`status/`·`runs/`·`events/`·`snapshots/`·`alerts/`는 작업자 사용자만 쓰고, `control/viewers/`는 사이트 API만, `alerts-sent/`는 경고 메일 Lambda만 쓴다). `alerts/`(경고 기록, 덮어쓰지 않음)가 생기면 S3 알림이 경고 메일을 보낸다(spec 106). S3 알림 설정은 버킷당 하나라 `tms-smoke-live` 스택의 `aws_s3_bucket_notification`에만 둔다. 카메라 목록은 스택 변수 `cameras` 하나. 카메라마다 사진 30일·시청 신호 1일 뒤 지우는 수명 주기를 둔다(시연용 데이터). 영상은 IVS 비공개 채널로만 나가고 저장하지 않는다 (`specs/a-platform/022-smoke-live-infra/`)
- **RDS(PostgreSQL)는 서비스용 복사본이다.** 정본은 S3 Silver다. 대시보드 관측(`obs`)·기준 정보(`ref`)는 `tms-dashboard-load`가 원본에서 C의 Silver 규칙으로 채우고, 언제든 `backfill`로 다시 만들 수 있다. 측정값이 없는 칸은 0이 아니라 null + 상태 번호로 둔다. (`specs/a-platform/012-dashboard-rds-load/`)

## Terraform 규칙

- 버전: `required_version = "~> 1.15.0"`, AWS provider `~> 6.0`. 루트에 `.terraform-version` (`1.15.8`).
- `.terraform.lock.hcl`은 커밋한다.
- **backend 설정은 각 스택의 `backend.tf`에 하드코딩한다.** `-backend-config` 파일, `*.backend.hcl` 파일은 만들지 않는다. 팀원이 파일을 주고받지 않고 `terraform init`만으로 동작해야 한다.
  ```hcl
  terraform {
    backend "s3" {
      bucket       = "smokestack-tfstate-952900391026"
      key          = "stacks/<스택이름>/terraform.tfstate"
      region       = "ap-northeast-2"
      use_lockfile = true
      encrypt      = true
    }
  }
  ```
- provider에 `default_tags` (`project = "tms"`, `managed_by = "terraform"`, `stack = "<스택이름>"`)를 둔다.
- 변수에는 `description`과 `type`을 쓴다. 비밀이 될 수 있는 변수는 `sensitive = true`.
- 작업 후 `terraform fmt -recursive`와 `terraform validate`를 실행한다.
- **AI 에이전트는 `terraform apply`, `destroy`, `import`, `state`를 실행하지 않는다.** `plan` 결과를 보여주고 사람이 실행한다.

## 비밀값 규칙 (저장소가 Public이다)

- API 키는 SSM Parameter Store **표준 등급, SecureString**에 사람이 콘솔로 직접 등록한다. (예: `/tms/collector/api-key`)
- Terraform은 파라미터 **이름**만 참조한다. `aws_ssm_parameter`로 값을 넣지 않는다. (상태 파일에 평문으로 남기 때문)
- 코드, tfvars, 예시 파일, spec 문서, 커밋 메시지, 로그 어디에도 실제 키 값을 쓰지 않는다.
- `.gitignore`: `.terraform/`, `*.tfstate`, `*.tfstate.*`, `*.tfvars` (단 `*.tfvars.example` 은 커밋), `crash.log`, `.env`

## 수집 Lambda 규칙

- 10분마다 실행, 공개 API 전체 스냅샷을 받아 S3에 gzip 원문 + 메타 파일로 저장한다.
- 응답 SHA-256 해시를 `tms_cleansys/_state/latest.json`에 기록하고, 이전 해시와 다를 때만 원문을 저장한다. 실행 시각은 매번 기록해 "갱신 없음"과 "수집 중단"을 구분한다.
- 원본 경로: `tms_cleansys/ingest_date=YYYY-MM-DD/hour=HH/run_ts=YYYYMMDDTHHMMSSZ/snapshot.json.gz` (+ `snapshot.meta.json`, `manifest.json`, `_SUCCESS`)
- 확정 표지: 원문 점검을 통과한 폴더에만 `manifest.json` → `_SUCCESS`를 마지막에 쓴다. **읽는 쪽은 `_SUCCESS`가 있는 폴더만 완성된 스냅샷으로 본다.** 표지가 있는 폴더는 다시 쓰지 않는다. (`specs/a-platform/007-ktms-bronze-success-marker/contracts/bronze-snapshot-folder.md`)
- 상태 파일: `tms_cleansys/_state/latest.json` (`sha256_raw`, `last_changed_at`, `last_checked_at`, `raw_key`)
- `reserved_concurrent_executions`는 쓰지 않는다. 계정 동시 실행 한도가 10이면 설정할 수 없다. 한도 상향 후 상태 파일 경합 방지를 위해 `1`로 설정한다.
- API 키는 환경 변수로 받은 SSM 파라미터 **이름**으로 읽고, **핸들러 밖 전역 변수에 캐시**한다.
- 로그에는 **요약만** 남긴다: 수집 건수, 해시 변경 여부, 저장 경로, 소요 시간. API 응답 본문은 로그에 찍지 않는다.
- 로그 그룹은 Terraform으로 만들고 보존 기간 14일.
- Lambda 실행 역할은 최소 권한: 기본 로그 권한 + 원본 버킷 `s3:GetObject`/`s3:PutObject` + SSM 파라미터 1개 `ssm:GetParameter` + `alias/aws/ssm` 복호화.
- 외부 패키지를 추가하지 않는다 (표준 라이브러리 + boto3).

## 스케줄·알림 규칙

- EventBridge Scheduler: `cron(0/10 * * * ? *)` (매시 00분부터 10분 단위), 시간대 `Asia/Seoul`, 유연한 시간 창 OFF, 전용 호출 역할.
- Lambda `Errors` 알람 → SNS 토픽 → 이메일 구독 (이메일 주소는 tfvars에 쓰지 않고 `TF_VAR_alert_email` 환경 변수로 전달).

## Git 규칙

- AI 에이전트는 사용자가 요청하면 `git add`와 `git commit`을 실행할 수 있다. 작성자는 각자 본인 git 설정을 쓴다.
- AI 에이전트는 `git push`, `git checkout`/`git switch`, `git branch`, `git merge`, `git rebase`, `git reset`, `git stash`, `git clean`, `git restore`를 실행하지 않는다. 브랜치 작업과 push는 사람이 한다.
- 허용: `git status`, `git diff`, `git log` 같은 읽기 명령.
- 커밋은 작업 단위로 나눈다. 커밋 메시지는 `feat:`, `fix:`, `chore:`, `docs:` 같은 유형 뒤에 한국어로 무엇을 왜 바꿨는지 쓴다.
- `main`은 보호됨: PR 필수, 승인 1명. Merge commit / Squash / Rebase 세 방식 모두 허용되어 있다. 작업 단위 커밋을 남기려면 Merge commit 또는 Rebase로 합친다.
- 브랜치: GitHub 이슈의 Development → "Create a branch"로 만들고, GitHub가 붙인 `<이슈번호>-<이슈 제목>` 이름을 그대로 쓴다. (예: `12-cems-athena-eda-환경-jsonl-parquet-1회-변환`) PR 본문에 `Closes #<이슈번호>`를 쓴다.

## 하지 말 것

- 수집 스케줄을 끄거나 주기를 바꾸는 변경을 사용자 확인 없이 하지 않는다.
- 원본 버킷의 객체를 삭제·덮어쓰는 코드나 수명 주기 규칙을 사용자 확인 없이 추가하지 않는다.
- 비밀값을 출력하거나 파일에 쓰지 않는다.
