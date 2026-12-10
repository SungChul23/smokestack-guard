# Research: 팀 운영 현황판 (020)

조사일 2026-12-02. AWS 문서는 공식 사용 설명서(docs.aws.amazon.com/quicksight, /quick)에서 읽은 것만 사실로 적고, 찾지 못한 것은 "확인 못 함"으로 적는다. 계정 상태는 AWS CLI로 읽었다(읽기 전용).

## R1. 도구 범위 — Quick은 현황판(Quick Sight)만

- **결정**: AWS Quick 중 Quick Sight(대시보드·데이터셋)만 쓴다. 채팅 에이전트·Index·Flows·Automate는 서비스에 붙이지 않는다(팀 내부 실험만).
- **이유**:
  - 사용자용 에이전트(D, 입력 가드·Bedrock Guardrails 017/018), 문서 검색(016 Bedrock 지식 기반), 리포트(D 운영 요약 CSV·PDF)가 이미 있다. Quick으로 다시 만들면 같은 질문에 다른 답, 안전장치 우회, 지식 기반 두 벌이 생긴다.
  - 공식 리전 표에서 **서울(ap-northeast-2)은 "Agentic Features: No"**다(https://docs.aws.amazon.com/quicksight/latest/user/regions.html). 데이터가 모두 서울에 있으므로 에이전트 기능은 애초에 쓰기 어렵다.
  - 대시보드·데이터셋 **작성은 Enterprise 플랜에서만** 된다(요금 페이지: Essentials·Professional은 보기만). 지금 계정이 Enterprise다.
- **대안**: OpenSearch Dashboards(014) 확장 — 로그 보관이 14·28일이라 장기 추이를 못 보고, 예측 채점(60분 뒤 실제와 결합)은 SQL이 자연스럽다. React 화면(D)에 운영 탭 추가 — 사용자용 화면에 팀 지표를 섞게 되고 D의 일이 늘어난다.

## R2. 계정 현재 상태 (CLI로 확인)

| 항목 | 값 |
|---|---|
| 에디션 | ENTERPRISE (`describe-account-subscription`) |
| 계정 이름 | smokestack-guard |
| 삭제 방지 | 켜짐 (`TerminationProtectionEnabled: true`) |
| 사용자 | 1명, 이름 `952900391026`(루트), 역할 "관리자 프로(엔터프라이즈)" |
| 인증 | `IDENTITY_POOL`, 네임스페이스 `default`, ID 저장소 QUICKSIGHT |
| **용량 리전(SPICE)** | **ap-northeast-2** (`list-namespaces` CapacityRegion) |
| VPC 연결·데이터 소스 | 없음 |

- 요금(공식 요금 페이지, 날짜 표시 없음, ©2026): Enterprise 사용자당 월 $40 + 계정당 월 $250. **30일 Enterprise 체험**은 25명까지 사용자 요금·기본료 면제, 끝나면 Enterprise로 청구. SPICE 추가 용량 GB당 월 $0.38.
- 체험 종료일(T001, 2026-12-02 확인): **Quick 구독 화면에는 종료일이 나오지 않는다.** 화면에 보이는 것은 "작성자 및 관리자: 활성, 사용자 요금제", "독자: 활성, 사용자 요금제", **"Amazon Q in Quick: 활성 — 계정에 월별 지원 수수료가 청구됩니다"**, "픽셀 퍼펙트 보고서: 비활성"뿐이다. 그래서 다음 두 가지로 확인한다.
  - 결제 콘솔(Bills)에서 Quick 항목이 $0으로 찍히는지 1~2일 뒤 본다. 비용 탐색기에는 12-02까지 Quick 요금 기록이 없다(하루 늦게 반영).
  - 예산 알림 `tms-quick`(`tms-foundation`, 월 $1, 실제·예상 100%)을 apply해 첫 청구를 바로 안다.
  - Amazon Q in Quick의 월 기본료가 요금 페이지의 "계정당 월 $250"으로 보인다. 현황판은 자연어 질문(Q)이 꼭 필요하지 않으므로, 체험 뒤에도 쓴다면 Q를 끄면 기본료가 빠지는지 결제 화면에서 확인한다(확인 못 함).
- SPICE: "다른 리전에는 구입하지 않으면 SPICE 용량이 없다"(spice.html). 우리 용량 리전이 서울이라 서울 데이터셋에 SPICE를 쓸 수 있다.

## R3. 데이터베이스 인증 — 비밀번호 계정 + Secrets Manager (원칙 II 예외)

- **사실**:
  - 우리 DB 계정은 모두 **IAM 인증 전용, 비밀번호 없음**(`001_schemas_roles.sql`, 012 research R4).
  - Quick의 RDS·PostgreSQL 데이터 소스 인증은 사용자 이름·비밀번호이다. SCRAM을 지원한다(supported-data-sources.html). **RDS PostgreSQL IAM DB 인증은 문서에서 찾지 못했다**(Redshift만 IAM 파라미터가 있다). 지원하지 않는 것으로 보고 설계한다.
  - Quick은 비밀번호 대신 **Secrets Manager 비밀**을 받을 수 있다(secrets-manager-integration.html). 비밀 형식은 `{"username": "...", "password": "..."}`이고 나머지 키는 무시한다. 관리자가 콘솔 "Manage Quick → Security & permissions → AWS Secrets Manager"에서 비밀을 고르면 `aws-quicksight-secretsmanager-role-v0` 역할이 생겨 그 비밀만 읽는다. AWS 관리형 KMS 키면 추가 설정이 없다. 비밀 지정은 API로만 할 수 있다(콘솔에서는 ARN만 보인다).
  - Terraform `aws_quicksight_data_source.credentials`는 `secret_arn` 또는 `credential_pair`(sensitive지만 **상태 파일에 평문**으로 남음)를 받는다(provider 6.74 스키마 확인).
- **결정**:
  - 현황판 전용 DB 계정 `tms_ops_reader`를 **비밀번호로** 만든다(IAM 인증 아님).
  - Terraform은 Secrets Manager 비밀의 **껍데기**(`aws_secretsmanager_secret`, 값 없음)만 만든다.
  - 비밀번호는 사람이 정해 ① DB에 `ALTER ROLE … PASSWORD`, ② 비밀에 `put-secret-value`로 같은 값을 넣는다. 코드·tfvars·상태 파일·문서에 값이 남지 않는다.
- **원칙 II 문구와의 차이**: 원칙은 "SSM Parameter Store SecureString"이다. Quick은 SSM을 읽지 못하고 Secrets Manager만 받는다. 원칙의 뜻(사람이 직접 넣고 코드는 이름만)은 지킨다. 저장소에도 이미 Secrets Manager 선례가 있다(RDS 관리자 비밀, `tms-database`). → plan Complexity Tracking
- **대안**:
  - `credential_pair`로 Terraform에 비밀번호 전달 — 상태 파일 평문이라 금지.
  - 데이터 소스를 콘솔에서 만들고 비밀번호를 사람이 입력 — 원칙 III(코드로 만든다)과 어긋나고 재현이 안 된다. 기각.
- **비밀번호 교체**: 자동 교체를 걸지 않는다. 교체하면 DB와 비밀을 함께 바꿔야 하는데 교체 Lambda가 필요하다. 필요할 때 사람이 두 곳을 같이 바꾼다(quickstart).

## R4. 네트워크 — VPC 연결

- **사실**(vpc-creating-a-connection-in-quicksight-console.html, vpc-subnets.html, vpc-security-groups.html, vpc-sample-rules.html, API_CreateVPCConnection.html):
  - Enterprise에서 비공개 DB에 VPC 연결로 접근한다.
  - 서브넷은 2개 이상이고 각각 다른 AZ여야 한다. 보안 그룹은 1개 이상 필요하다.
  - **실행 역할**: 신뢰 주체 `quicksight.amazonaws.com`. 권한은 `ec2:DescribeSecurityGroups`, `ec2:DescribeSubnets`, `ec2:CreateNetworkInterface`, `ec2:DeleteNetworkInterface`, `ec2:ModifyNetworkInterfaceAttribute` (문서 예시가 Resource `*`).
  - Quick 네트워크 인터페이스(QNI)는 2개 이상 생기고 서브넷에서 사설 IP를 받는다.
  - QNI 보안 그룹은 **상태 비저장(stateful 아님)**이라 돌아오는 트래픽을 위해 **들어오기를 모든 TCP 포트로 DB 보안 그룹에서** 허용해야 한다. 나가기는 DB 포트를 연다. DB 보안 그룹은 QNI 보안 그룹에서 DB 포트를 허용한다. 문서는 이 절이 "2023-04-27 이전에 만든 연결"에 해당한다고 적었지만, 이후 연결의 규칙은 적혀 있지 않다. 그래서 문서의 규칙을 그대로 따른다(모든 TCP 허용의 출처를 DB 보안 그룹으로 좁혀 안전).
  - 예시는 MySQL·Redshift만 있고, PostgreSQL 5432는 같은 모양으로 적용한다(추론).
  - Quick과 VPC는 같은 리전이어야 한다.
- **결정**:
  - 서브넷: `tms-db-a`, `tms-db-c`(RDS와 같은 서브넷, 경로는 VPC 로컬만, 인터넷 불필요).
  - 보안 그룹 `tms-quick`을 **tms-network 스택**에 추가한다(모든 SG를 한곳에서 관리하는 기존 방식, `loader` 선례). 규칙 3개:
    - quick ← db 모든 TCP
    - quick → db 5432
    - db ← quick 5432
  - VPC 연결·실행 역할은 새 스택 `tms-ops-dashboard`에 둔다.
- **비용**: VPC 연결과 인터페이스 자체 요금은 요금 페이지에 없다. NAT를 쓰지 않는다.

## R5. 데이터 모양 — DB가 집계하고 Quick은 받아서 그린다

- **결정**: 채점·커버리지·사례·실행 지표를 **DB 뷰**(마이그레이션 `011_ops_views.sql`)로 계산하고, Quick 데이터셋은 그 뷰를 그대로 가져온다.
- **이유**:
  - **SC-001(SQL 결과와 한 건도 다르지 않음)**: 계산 규칙이 SQL 한 곳에만 있으면 Quick 계산 필드와 어긋날 일이 없다. 원칙 VI(수작업 기준선과 대조)를 그대로 만족한다.
  - **크기**: 판정 원본은 하루 약 20만 행(48회 × 4,100)이다. 회차·항목·슬롯 단위로 집계하면 하루 수백 행이라 SPICE 용량·요금이 사실상 0이다.
  - 같은 뷰를 나중에 D 화면이나 에이전트가 읽어도 같은 숫자가 나온다(FR-052).
- **진입 예측 여부**: 모델 응답의 `entry_pred_60m`(모델이 자기 임계값으로 정한 0/1, `ml.prediction."values"`)을 그대로 쓴다. 모델마다 임계값이 달라도(S3-C 0.318, N4.1-C 0.389) 뷰가 임계값을 알 필요가 없다. 12-01 손 채점은 반올림한 임계값(0.3183·0.3894)으로 했으므로 구현 때 두 방식이 같은지 대조한다(quickstart §3).
- **정답**: 019의 `ml.v_decision_outcome.actual_entry_60m`(+30·+60분 중 하나라도 ≥ 90, 학습 라벨과 같음)을 그대로 쓴다. 새 정의를 만들지 않는다(원칙 V).

## R6. 갱신 — SPICE 증분 갱신 30분

- **사실**(refreshing-imported-data.html):
  - 전체 갱신은 Enterprise에서 최소 매시간이다.
  - **증분 갱신**(Enterprise, PostgreSQL 같은 SQL 데이터 소스)은 15분·30분·매시간 등을 고를 수 있고, 지정한 되돌아보기 기간만 다시 읽는다.
  - 예약 갱신은 예정 시각 10분 안에 실행된다.
  - 15·30분·매시간 예약은 다른 예약과 같이 둘 수 없다.
- **결정**:
  - 집계 데이터셋은 SPICE 가져오기 + **증분 30분**, 되돌아보기 **2일**(기준 칸의 60분 뒤 실제 값이 늦게 들어와 채점이 바뀌므로).
  - 사례 목록도 같다.
  - 실행 지표는 작아서 같은 방식으로 한다.
- **SC-004(1시간 안)**: 30분 + 실행 지연 10분 = 최대 약 40분.
- **직접 조회를 쓰지 않는 이유**: 화면을 열 때마다 RDS에 집계 쿼리가 가고, RDS가 꺼지면(`rds_enabled=false`, dev 운영) 화면이 비어 버린다. SPICE는 마지막 값을 보여 준다(Edge case: DB가 꺼져 있을 때).
- **부하**: 증분 갱신은 최근 2일(약 40만 판정 행)만 집계한다. 구현 때 실행 계획을 보고 필요하면 `ml.decision (measured_at)` 인덱스를 확인한다(PK 앞 칸이 measured_at이라 이미 쓰일 것으로 본다).

## R7. 수집·계약 데이터(B·C) — 수집 Lambda가 한 줄 JSON으로 다시 써서 Athena로 읽기

(2026-12-02 개정: 처음에는 012 매일 적재가 RDS `ops`로 옮기는 안이었다. MVP를 역할 5개로 넓히면서 D·비용과 같은 경로로 묶었다 — R12)

- **사실**: 누락률 리포트(`reports/missing_rate/date=…/report.json`)와 Silver·계약 검사 실행 기록(`silver2/_runs/<테이블>/*.json`)은 **여러 줄로 들여쓴 JSON**이다(12줄, 40줄 이상). Athena의 JSON SerDe는 한 줄에 객체 하나를 요구해 그대로는 못 읽는다.
- **결정**: 새 수집 Lambda `tms-ops-collect`(R12)가 매일 이 파일들을 읽어 필요한 칸만 **한 줄 JSON(JSONL)**으로 현황판 전용 버킷에 쓴다. Quick은 Athena로 읽는다. 원본 버킷에는 **읽기만** 한다(원칙 I).
- **기각한 안**:
  - 012 매일 적재로 RDS `ops`에 넣기: 그 Lambda는 VPC 안이고 S3 엔드포인트만 있어서 D(서버 로그)·비용 API를 부를 수 없다(NAT 기본 0). B·C만 따로 가면 경로가 두 개가 된다.
  - 쓰는 쪽이 한 줄 JSON으로 바꾸기: 지난 기록은 소급되지 않는다.
  - Glue 크롤러·Ion SerDe: 여러 줄 JSON을 읽는지 확인 못 함.

## R8. 에이전트(D)·비용(A) 데이터 — 서버 로그와 비용 탐색기를 매일 요약

- **에이전트**:
  - D의 활동 기록은 한 줄 JSON으로 CloudWatch `/tms/app/agent`에 남는다(`log_type: "activity"`, 이벤트 `agent_ask`·`agent_guard`, D 102 브랜치 `activity_log.py`). 같은 줄이 014 라우터를 거쳐 OpenSearch `activity-*`로도 간다.
  - CloudWatch 로그 보관은 **14일**(`tms-app`), OpenSearch 활동 인덱스는 28일이다.
  - **결정**: OpenSearch가 아니라 **CloudWatch Logs Insights**로 전날 하루를 요약한다(질문 수, 가드 차단·실패 수, 응답 시간). 이유는 다음과 같다.
    - OpenSearch는 IAM 접근 제어(FGAC)라 Quick이나 새 역할을 연결하려면 접근 정책·역할 매핑을 고쳐야 한다.
    - 비용 때문에 OpenSearch를 끌 수 있다(`opensearch_enabled`).
    - CloudWatch가 원본이다(014).
  - 14일이 지나면 원본이 사라지므로 매일 요약을 남기는 것이 FR-042다. 지난 기록은 14일 안에서만 다시 만들 수 있다.
  - 102가 배포되기 전에는 이벤트가 없어 0행이다. 응답 시간 칸 이름은 구현 때 102 `chat.py`의 `agent_ask` 필드로 맞춘다.
- **비용**:
  - 비용 탐색기 `GetCostAndUsage`로 전날 하루를 **서비스별**, **크레딧·환불 빼기 전**(`RECORD_TYPE`이 Credit·Refund가 아닌 것) 금액으로 가져온다.
  - 이 계정은 크레딧이 있어서 그냥 보면 0에 가깝다(`tms-foundation` 예산도 크레딧 전 금액으로 알림).
  - 요청당 $0.01, 하루 1번이다.
- **기각한 안**: Quick OpenSearch 데이터 소스(위 접근 문제), 비용 내보내기(Data Exports) + Athena(설정이 크고 하루 단위 요약이면 API로 충분).

## R9. 실행 성공률 — 기대 회차 대비 성공 회차

- **사실**: `ml.run`은 Save까지 간 실행만 남는다. 실패한 실행은 상태 머신 기록과 OpenSearch 실행 결과(019 US5)에만 있다. Quick은 Step Functions를 데이터 소스로 읽지 못한다.
- **결정**: 플랫폼 탭은 **"기대 회차(예약이 켜진 30분 칸 수) 대비 성공 회차"**와 빈 칸 목록을 보인다. 실패 원인은 OpenSearch(014)에서 본다. 예약이 꺼진 기간을 구분하려고 플랫폼 탭에 "예약 켜짐 기간"을 수동 매개변수로 둔다. 예약 변경 이력은 코드에 있어 자동화하지 않는다.
- **대안**: 실패한 실행도 Save 단계 전에 `ml.run`에 남기도록 019 상태 머신을 바꾸기 — 019 범위라 여기서 하지 않는다. 필요하면 019 후속으로 제안한다.

## R10. 코드로 관리하는 범위

| 대상 | 방법 | 이유 |
|---|---|---|
| 보안 그룹 `tms-quick` + 규칙 | Terraform `tms-network` | 기존 방식 |
| VPC 연결 실행 역할, VPC 연결, 비밀 껍데기, 데이터 소스, 데이터셋, 갱신 예약 | Terraform 새 스택 `tms-ops-dashboard` | 원칙 III. provider 6.74에 `aws_quicksight_vpc_connection`·`_data_source`·`_data_set`·`_refresh_schedule`가 있음 |
| DB 계정·뷰·권한 | 마이그레이션 `011_ops_views.sql` | 기존 방식(012 `migrate`) |
| 비밀번호 값 | 사람(SQL + `put-secret-value`) | 원칙 II |
| Quick의 Secrets Manager 접근 허용 | 사람(콘솔 Security & permissions) | 콘솔 기능. 데이터 소스보다 먼저 |
| 분석·대시보드(차트 배치) | ~~콘솔~~ → 정의 코드 + 사람이 배포 (R13) | 처음에는 정의 JSON이 길어 콘솔로 정했으나 R13에서 바꿈 |
| 대시보드 백업 | 사람이 자산 묶음 내보내기(`start-asset-bundle-export-job`, `QUICKSIGHT_JSON`, 다시 가져오기 가능)로 저장소 `services/ops-dashboard/bundle/`에 둔다 | 콘솔 작업물을 코드로 남김. 비밀값은 들어 있지 않은지 저장 전 확인 |

- (R12 추가) 수집 Lambda·현황판 버킷·Glue 테이블·Athena 작업 그룹·Quick Athena 데이터 소스와 그 역할도 같은 스택 `tms-ops-dashboard`에서 Terraform으로 만든다. 수집 코드는 `services/ops-collect/`.
- 단계 나누기: 데이터 소스는 비밀값과 콘솔 허용이 끝나야 만들 수 있다. 그래서 `data_source_enabled` 변수(기본 false)로 나눈다. 019 `inference_code_uri`와 같은 방식이다.

## R11. 루트 사용자 (운영 제약 예외)

- 구독과 유일한 관리자가 루트다(사용자 결정, 2026-12-02). 원칙 "운영 제약: 루트 사용자로 작업하지 않는다"와 다르다.
- Terraform 리소스의 Quick 권한 주체(`permission.principal`)는 Quick 사용자 ARN(`arn:aws:quicksight:ap-northeast-2:952900391026:user/default/952900391026`)을 변수로 받는다. 나중에 IAM 사용자 관리자로 바꾸면 변수만 바꾼다.
- 정리 시점: 팀원 초대(US5) 때 IAM 사용자 관리자를 만들고 루트의 관리 권한을 내린다. → plan Complexity Tracking

## R12. 수집 Lambda `tms-ops-collect` (B·C·D·비용)

- **모양**: 기존 모듈 `infra/modules/scheduled-collector`(Lambda + 역할 + 예약 + 로그 + 오류 알람)를 쓴다. Python 표준 라이브러리 + boto3, **VPC 밖**(S3·CloudWatch Logs·비용 탐색기 API를 바로 부름, NAT 불필요).
- **예약**: 매일 10:00 KST. 그 전에 끝나는 일이 세 가지라 그 뒤로 잡는다.
  - 누락률 리포트 09:00 KST(`generated_at` 00:00Z)
  - Silver 03:00대
  - 계약 검사 03:30대
- **하는 일**(한 번 실행에 네 가지, 하나가 실패해도 나머지는 진행하고 실패를 기록):

| 종류 | 읽는 곳 | 쓰는 곳 (현황판 버킷) | 다시 만들기 |
|---|---|---|---|
| `collect_daily` | `reports/missing_rate/date=D/report.json` | `ops/collect_daily/dt=D/part.jsonl` | 원본이 남아 있어 언제든 |
| `pipeline_run` | `silver2/_runs/{ktms,ktms_ml_ready,ktms_ml_ready_check,ktms_synth,ktms_synth_ml_ready}/*.json` (그날 만들어진 것) | `ops/pipeline_run/dt=D/part.jsonl` | 언제든 |
| `agent_daily` | Logs Insights `/tms/app/agent`, 전날 KST 하루 | `ops/agent_daily/dt=D/part.jsonl` | 14일 안 |
| `cost_daily` | 비용 탐색기, 전날 | `ops/cost_daily/dt=D/part.jsonl` | 언제든(요청 비용) |

- 같은 날짜를 다시 돌리면 그 날짜 파일을 덮어쓴다(멱등). 입력 `{"date": "YYYY-MM-DD"}` 또는 `{"from": …, "to": …}`로 지난 날짜를 다시 만든다.
- **버킷**: 새 버킷 `smokestack-tms-ops-952900391026`. 원본·결과 버킷과 따로 둔다(AGENTS.md 버킷 분리 관례). 요약은 다시 만들 수 있지만 서버 로그 요약은 14일이 지나면 다시 못 만들어서 수명 주기 규칙을 두지 않는다. Athena 결과는 같은 버킷 `athena-results/`에 두고 7일 뒤 지운다.
- **읽는 쪽**: Glue DB `tms_ops` + 테이블 4개(JSON SerDe, `dt` 파티션 프로젝션) + Athena 작업 그룹 `tms-ops`. Quick은 **Athena 데이터 소스**(전용 역할: Athena 쿼리, Glue 읽기, 버킷 읽기·결과 쓰기)로 읽고 SPICE로 매일 가져온다.
- **권한(수집 Lambda)**:
  - 원본 버킷 `s3:GetObject`·`s3:ListBucket`은 위 두 prefix만
  - 현황판 버킷 `s3:PutObject`는 `ops/*`만
  - `logs:StartQuery`·`logs:GetQueryResults`는 `/tms/app/agent`
  - `ce:GetCostAndUsage`는 `*`(리소스 지정 불가)
- **비용**: Lambda 하루 1번, 비용 탐색기 하루 $0.01, Logs Insights 스캔(하루 로그 MB 단위, GB당 $0.0076)·Athena 스캔(KB 단위)·S3는 사실상 0이다.

## R13. 현황판 화면을 정의 코드로 만든다 (2026-12-02, 콘솔 결정을 바꿈)

- **결정**: 분석·대시보드를 Quick Definition JSON으로 만든다. JSON은 `services/ops-dashboard/definition/build.py`가 만들고(같은 모양의 차트는 함수 하나), `deploy.py`가 분석 `tms-ops-dashboard`와 대시보드 `tms-ops-dashboard`를 만들거나 고친 뒤 새 버전을 게시한다. 실행은 사람(WSL)이 한다.
- **이유**: 탭 5개·시각화 28개를 콘솔에서 하나씩 만들면 재현이 안 되고(원칙 III) 고칠 때마다 손이 많이 간다. 정의 API(`create-analysis`/`create-dashboard --definition`)로 저장소에 남고 다시 만들 수 있다. 처음 우려한 "JSON이 길다"는 Python 함수로 줄였다.
- **검사**: `tests/test_definition.py`가 칸 이름·계산 필드·FieldId 중복·정렬·격자 범위를 Quick에 올리기 전에 본다(CI `ops-dashboard-definition`). 식 문법과 시각화 규칙은 Quick이 배포 때 검사한다(실패하면 deploy.py가 오류를 출력).
- **주의**: 콘솔에서 고친 내용은 다음 배포에서 덮어써진다. 화면을 바꿀 때는 build.py를 고친다. 자산 묶음 백업(T052)은 정의 코드가 대신한다.
- **필터**: 첫판은 필터 없이 항목(NOx·SOx)을 표의 묶음으로 나눈다. 기간 필터는 화면을 본 뒤 더한다.
- **대안**: 콘솔에서 만들고 자산 묶음으로 백업 — 재현은 되지만 고치기가 콘솔 작업이라 기각. Terraform `aws_quicksight_dashboard`의 definition 블록 — HCL로 쓰면 더 길고 plan 차이가 읽기 어려워 기각.

## R14. 탭 순서·역할 머리말, 상태 머신 3개, 공단 쪽 장애 분리 (2026-12-02, 첫 화면 검토 뒤)

- **탭 순서**: A → B → C → D → E. 탭마다 머리말에 하는 일·미션(AGENTS.md)·KPI(정의·목표)를 적는다. 목표는 KPI 카드 부제와 추이 그래프의 목표 기준선(빨간 점선)으로 보인다. KPI 카드 조건부 색은 쓰지 않는다: 값만 있는 KPI에는 비교 조건 색을 둘 수 없고(`Comparison method based conditional formatting expression cannot be defined when the field well has only value field defined`), `NOT`도 받지 않으며, 대부분 이유 없는 INTERNAL_FAILURE로 실패했다. 변형별 임시 분석으로 원인을 찾는 `definition/probe.py`로 확인(2026-12-02). 테마 `tms-ops`(색약에서도 구분되는 차트 색 순서)를 deploy.py가 만든다.
- **A = 상태 머신 3개**: 추론만 보던 것을 `tms-inference`·`tms-silver2-ktms`·`tms-dashboard-load` 실행 전체로 넓혔다. 수집 Lambda가 매일 `states:ListExecutions`로 그날(KST) 시작한 실행을 실행마다 한 줄(`tms_ops.sfn_run`)로 쓴다. 실패면 `DescribeExecution`의 오류 이름만 남긴다(원인 문장은 입력 값이 들어 있을 수 있어 남기지 않음). AWS가 실행 기록을 90일 보관하므로 지난 기록을 다시 만들 수 있다. C 탭은 실행 성공 대신 데이터가 계약을 지켰는지(검사 통과·중복 키·위반)를 본다.
- **B = 공단 쪽 장애 분리**: 2026-11-27 17:30 ~ 11-30 09:00 KST 128칸 공백은 공개 API가 같은 응답만 돌려준 것이다. 근거: tms-collector 로그에서 그 사이 10분마다 390회 모두 정상 실행, 11-27 20:10 이후 응답 해시 변경 없음, 수집 오류 0건. 이런 구간은 사람이 근거와 함께 `services/ops-collect/source_outages.json`에 적고, 수집 Lambda가 누락 칸 중 그 구간에 든 칸을 `source_outage_slots`로 따로 센다. **원본 리포트와 전체 누락률은 지우거나 고치지 않는다**(전체 누락률은 참고 카드로 남김). KPI는 수집 책임 누락률 = (누락 − 장애) / (기대 − 장애).
  - 대안: 원본 리포트에서 해당 날짜를 지움 — 원칙 I·정직성에 어긋나 기각. 수집기 로그로 자동 판정 — 로그가 14일 뒤 지워져 나중에 다시 계산할 수 없고, "API가 멈춘 것"과 "그 시간에 측정값이 원래 없는 것"을 사람이 확인해야 해서 등록부로 정함.
- **KPI 목표**: A·B·C는 정했고, D·E는 제안값 (안)으로 표시하고 담당이 확정한다(contracts §5).
- **챗봇**: 현황판 D 탭은 에이전트의 사용량·오류·응답 시간을 본다. Quick 안의 대화형 기능은 서울 리전에서 제공되지 않고, spec에서 만들지 않기로 했다(사용자용 챗봇은 D의 관제 화면).
- **검사**: `tests/test_api_model.py`가 정의·테마를 botocore Quick API 모델로 검사(필수·형식·선택지 값). 식 문법은 배포 때 Quick이 검사한다.

## R15. 팀원·멘토는 본인 IAM 사용자로 Quick 독자가 된다 (2026-12-03, 초대 방식 바꿈)

- **결정**: 이메일 초대(Quick 전용 비밀번호) 대신, 팀원(tms-member 4명)과 멘토(tms_mentor)가 이미 쓰는 IAM 사용자로 Quick을 연다. Terraform 그룹 `tms-quick-readers`에 `quicksight:CreateReader`를 **자기 자신(`${aws:userid}`)에게만** 준다. 처음 열 때 나오는 "Welcome to Quick → Continue"로 독자가 된다. 대시보드 보기 공유는 deploy.py가 독자 전원에게 준다(`--share-only`).
- **이유**: 이메일 초대는 AWS 콘솔에 IAM으로 로그인된 브라우저에서 IAM 등록 화면으로 넘어가 `quicksight:CreateUser` 권한 오류가 났다. 모두 IAM 사용자가 있어 비밀번호를 하나 더 만들 필요가 없다.
- **권한 범위**: 독자 등록만. 작성자·관리자 등록(`CreateUser`·`CreateAdmin`)은 주지 않는다. 팀 그룹(콘솔에서 만든 tms-member·tms-mentor)은 건드리지 않고 그룹을 따로 둔다(tms-rag-users와 같은 방식).
- 이메일로 먼저 만든 Quick 사용자 5명은 지운다(같은 사람이 두 번 등록되지 않게).

## R16. B · 연기 라이브 탭 (2026-12-09, #138)

- **결정**: 연기 라이브(B 105, A 022)를 B의 두 번째 탭 "B · 연기 라이브"로 보인다. 수집 Lambda `tms-ops-collect`가 기존 매일 10:00 실행에서 표 세 개를 더 쓴다: `smoke_live_daily`(카메라·날짜마다 한 줄), `smoke_event`(그날 확정된 경보마다), `smoke_viewers_5m`(5분 칸마다). 새 예약·새 Lambda는 없다.
- **원천** (모두 읽기만):
  - 카메라 목록: SSM 설정 `/tms/app/config/smoke-live-cameras`(022가 씀, 카메라 → IVS 채널 ARN·이름). 카메라를 늘려도 이 코드는 그대로다.
  - 기록 버킷 `smokestack-vision-live-…/smoke-live/<camera>/`: `runs/<run>/series/<UTC 분>.jsonl` 파일 **이름**으로 분석한 분을 세고, `events/*.json`에서 그날(KST) 확정된 경보를 읽는다. 경보 파일은 확정·종료 때 덮어써지므로 그날 0시 이후 고친 파일만 연다. 사진·상태·시청 신호는 읽지 않는다.
  - CloudWatch `AWS/IVS`(차원 `Channel` = 채널 ID): `LiveInputTime`(송출 초, 합), `ConcurrentViews`(동시 시청, 최대·평균), `LiveDeliveredTime`(시청 초, 합). 하루 한 번 `GetMetricData` 한 요청(카메라 3대 × 6개).
- **KPI는 하나, 송출 효율** = Σ(그 1분에 `ConcurrentViews` 최대 ≥ 1인 분의 `LiveInputTime`) ÷ Σ`LiveInputTime`. "보는 사람이 있을 때만 송출한다"(022·105)가 지켜지는지를 본다. 시청자가 떠난 뒤 작업자가 송출을 끄기까지 지연이 있어 100%는 나오지 않는다. 12-09 첫 시연(16:27~) 카메라별 76~82%라 목표는 (안) ≥ 80%, B가 확정한다. 처음 생각한 지표 여러 개(가동률·감지율 등)는 사용자 결정으로 줄였다(카드가 많으면 읽히지 않음).
- **보관**: IVS 1분 지표는 15일, 5분 지표는 63일 보관이다. 그보다 오래된 날을 다시 만들면 송출·시청 칸이 비거나 거칠다. 경보·분석 분은 기록 버킷에 남아 있는 한 다시 만들 수 있다.
- **개인정보**: IVS 지표는 수만 준다. 사람별 시청 기록은 만들지 않는다. 사진 경로·서명 URL도 요약에 남기지 않는다(`has_snapshot` 0/1만).
- **지금 시청 수**(CCTV 화면 "👁 N"): 현황판이 아니라 사이트 API `/api/smoke-live/status`에 `viewers`를 더하는 일이다(B의 `smoke_live.py`, 같은 이슈 #138, B 리뷰).
- **대안**:
  - OpenSearch(014)로 보기 — 연기 라이브는 보낼 로그가 없고(작업자는 연구실 PC, API는 접근 로그 없음), 하루 추이를 보는 목적에는 현황판이 맞아 기각.
  - 10분마다 도는 시청 수 수집 Lambda — IVS가 1분 지표를 이미 남기므로 하루 한 번 읽으면 충분해 기각.
  - IVS `ListStreamSessions`로 송출 시간 — 세션 시작·끝만 있고 시청과 같은 1분 칸으로 맞출 수 없어 `LiveInputTime`을 쓴다.
- **확인 (2026-12-09, 읽기만 로컬 실행)**: 12-09 하루(18시 무렵까지) 카메라 3대, 경보 150건(kooks1 85·kooks2 19·hoogovens67 46), 5분 칸 40개, kooks1 송출 3,286초 중 시청 있던 2,548초(77.5%). 6초 걸림.

## 검증 기록 (T053, 2026-12-03)

| 기준 | 결과 | 근거 |
|---|---|---|
| SC-001 12-01 채점이 SQL과 같다 | ✅ 같음 | E 탭 회차별 채점: 15:30 nox_clf N4.1-C 잡음 5·놓침 6·헛경보 21·정상 1,579·채점 불가 69(재현율 45.5%·정밀도 19.2%), 12:30 sox_clf S3-C 잡음 0·헛경보 3 — `baseline.sql` ①과 같다 |
| SC-002 놓친 위험과 이유를 1분 안에 | ✅ | E 탭 사례 표(결과·규칙·+30/+60분 값)와 "실제 진입 중 모델이 본 것"(이유별) |
| SC-003 읽기 계정 쓰기 실패 | ✅ (로컬 시험) | `services/dashboard-load/tests/test_ops_views.py` 읽기 전용 시험. 계정은 뷰 5개 SELECT만 |
| SC-004 반영 지연 | ✅ | 모델·플랫폼: 추론(:20·:50, 3분) 뒤 :26·:56 갱신 → 실행 뒤 약 6분. 수집·계약·에이전트·비용: 10:00 수집 → 11:00 반영 |
| SC-005 보기 사용자가 고칠 수 없다 | 일부 | 독자는 IAM 자기 등록(READER)과 대시보드 보기 권한만(R15). 실제 사용자 화면 확인은 남음(T050) |
| SC-006 로그 보관 기간을 넘는 추이 | ✅ | 수집·계약·비용·상태 머신 11-02부터(30일+). 에이전트는 14일 이전 원본이 없어 그 뒤부터 |
| SC-007 파이프라인에 영향 없음 | ✅ | 현황판은 읽기만. 12-02 17:50부터 추론 32회 모두 성공 |

- 12-02 17:50 추론 예약을 켠 뒤 N5.1-C 운영 채점이 30분마다 쌓인다. 새벽 4:00~7:00 NOx 7회 합계 재현율 약 65%(26/40)·정밀도 약 20%.
- 남은 일: 루트 관리자 교체(T049), 보기 사용자 확인(T050), KPI 목표 확정(contracts §5의 (안)).
