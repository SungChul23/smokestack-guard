# Research: 굴뚝 연기 라이브 경고 이메일

spec: [spec.md](./spec.md). 날짜: 2026-12-10.

## R1. 경고 판정을 어디서 하나 → 작업자

- **Decision**: 경고 기준(지속·면적)과 카메라별 쿨다운은 작업자(`smoke-video-analysis/src/live_worker.py`의 `LiveSession`)에서 판정한다. AWS 쪽은 판정하지 않고 메일만 만든다.
- **Rationale**:
  - "지속 10초 이상이 된 순간"은 프레임마다 결과를 보는 작업자만 안다. S3에 올라가는 이벤트 기록은 확정 순간(1.5초)과 종료 순간 두 번뿐이라, Lambda는 진행 중인 이벤트의 지속 시간을 모른다.
  - 카메라마다 작업자가 하나(spec 105 FR-017)라서 쿨다운 상태를 메모리에 두어도 경합이 없다. Lambda에서 하면 동시 실행끼리 상태 파일을 고치는 문제가 생긴다.
- **Alternatives considered**:
  - Lambda가 `events/`의 `ended` 기록으로 판정: 연기가 끝나야 메일이 가서 늦다(수십 초~수 분).
  - Lambda가 분 단위 시계열(`runs/.../series/`)을 읽어 판정: 1초마다 덮어써 알림이 초당 3건씩 생기고, 판정이 복잡하다.

## R2. 경고 시점의 최대 면적과 지속 시간

- **Decision**: 지속 시간 = 현재 프레임 시각 − 이벤트 시작 시각(`info["start"]`, 확정 기록의 `start_at`). 최대 면적 = 확정 순간 면적(`area_at_confirm`)부터 시작해 이후 프레임의 `area`(화면 대비 %, `union_area_pct`) 최댓값.
- **Rationale**: 확정 전 대기 프레임(최대 2장)의 면적은 `analyze_iter`가 넘겨주지 않는다. 그 프레임들은 확정 프레임과 0.5~1초 차이라 영향이 작고, 경고 기준(1%)은 그 뒤 8초 이상의 프레임으로 판단된다.
- **Alternatives considered**: `analyze_iter`가 대기 프레임 면적도 넘기게 바꾸기 → spec 104·105 코드와 테스트를 건드려 이번 범위에서 뺀다.

## R3. 경고 기록과 사진

- **Decision**:
  - 메일을 보낼 경고마다 `smoke-live/<camera>/alerts/<event_file>.json`을 **한 번** 쓴다(contracts/alert-record.md). 경고 ID = 이벤트 ID.
  - 경고 순간 사진을 한 장 더 찍어 `snapshots/<event_file>_alert.jpg`로 올린다. 확정 순간 사진(1.5초)보다 연기가 크게 보인다. 기존 `snapshots/` 경로라 작업자 권한과 30일 수명 주기를 그대로 쓴다.
  - 쿨다운으로 보내지 않은 경고는 기록하지 않고 개수만 센다(spec FR-005).
- **Rationale**: 경고 경로에는 한 번 쓰고 덮어쓰지 않는 파일만 생기므로, 알림이 파일 하나당 한 번만 생긴다. `events/`의 덮어쓰기(확정 → 종료)와 섞이지 않는다.
- **Alternatives considered**: `events/` 기록에 `alerted_at` 필드 추가 → 덮어쓸 때마다 알림이 생겨 Lambda가 다시 걸러야 하고, `schema_version` 1 계약을 바꿔야 한다.

## R4. S3 → 대기열 연결

- **Decision (기본안, 인프라를 A 스택에 둘 때)**: S3 버킷 알림(`s3:ObjectCreated:*`)을 카메라마다 한 규칙씩(`smoke-live/<camera>/alerts/` 접두어 + `.json` 접미어) SQS 대기열로 보낸다.
- **Rationale**: S3 알림 필터는 접두어·접미어만 되고 와일드카드(`smoke-live/*/alerts/`)가 안 된다. 수명 주기 규칙처럼 카메라 목록마다 규칙을 만든다(s3-layout.md와 같은 방식). 상태 파일(5초마다)·시계열(1초마다)은 접두어가 달라 알림이 생기지 않는다.
- **주의**: 버킷 하나에 알림 설정(`aws_s3_bucket_notification`)은 **하나만** 둘 수 있다. 그래서 버킷을 가진 스택(A의 `tms-smoke-live`)에 두는 것이 자연스럽다(R8).
- **Alternatives considered**:
  - EventBridge 경유(버킷의 EventBridge 알림을 켜고, 규칙에서 `smoke-live/*/alerts/*.json`을 와일드카드로 거름): 카메라가 늘어도 규칙을 고칠 필요가 없고 다른 스택에서 규칙을 가질 수 있다. 대신 버킷의 모든 쓰기(상태·시계열, 하루 수십만 건)가 EventBridge로 간다. AWS 서비스 이벤트는 기본 버스에서 요금이 없지만(대략, 요금표로 확인), 단계가 하나 늘어난다. **인프라를 B 별도 스택에 두면 이 방식을 쓴다.**
  - S3 → Lambda 직접 호출: 실패 재시도와 보관을 Lambda 비동기 설정으로 할 수 있지만, 대기열이 없어 실패분을 다시 넣기가 번거롭다. 사용자가 SQS를 쓰기로 했다.

## R5. 대기열과 재시도

- **Decision**: 표준 SQS 대기열 `tms-smoke-live-alert` + 실패분 보관함 `tms-smoke-live-alert-dlq`(14일 보관, `maxReceiveCount = 3`). Lambda 이벤트 소스 매핑은 `batch_size = 1`, `maximum_concurrency = 2`(설정 가능한 최솟값). 대기열 가시성 시간 제한 = Lambda 제한 시간의 6배(AWS 권장).
- **Rationale**: 경고는 하루 수십 건 이하라 한 건씩 처리해도 충분하다. 동시 실행을 2로 묶으면 같은 경고가 동시에 두 번 처리될 가능성이 줄어든다(R6). `reserved_concurrent_executions`는 계정 동시 실행 한도 문제로 쓰지 않는다(AGENTS.md).
- **Alternatives considered**: FIFO 대기열(중복 제거 5분) → S3 알림은 FIFO 대기열로 보낼 수 없다.

## R6. 중복 메일 막기

- **Decision**: Lambda는 메일을 보내기 전에 보낸 표시 `smoke-live/<camera>/alerts-sent/<event_file>.json`이 있는지 보고, 있으면 건너뛴다. 메일을 보낸 뒤 표시를 쓴다.
- **Rationale**: S3 알림과 SQS는 "최소 한 번" 전달이라 같은 알림이 두 번 올 수 있다(spec FR-009). 표시 경로는 `alerts/` 밖이라 표시를 써도 알림이 다시 생기지 않는다.
- **남는 위험 (받아들임)**: 같은 알림 두 개가 동시에 처리되거나, 메일 발송 직후·표시 쓰기 전에 Lambda가 멈추면 메일이 두 번 갈 수 있다. 하루 수십 건·동시 실행 2에서는 드물고, 메일이 안 가는 것보다 두 번 가는 쪽이 낫다.
- **Alternatives considered**: S3 조건부 쓰기(`If-None-Match: *`)로 먼저 "처리 중" 표시를 선점 → 발송이 실패하면 재시도가 표시 때문에 건너뛰어 경고를 잃는다. 이를 막으려면 상태를 두 단계로 관리해야 해서 이번에는 쓰지 않는다.

## R7. 메일 수단과 사진 링크

- **Decision**:
  - 경고 전용 SNS 토픽 `tms-smoke-live-alerts` + 이메일 구독. 운영 장애 알림 토픽(`tms-collector-alerts`)과 나눈다(받는 사람과 성격이 다름).
  - SNS 이메일은 **일반 텍스트**만 된다(그림을 넣을 수 없다). 메일에는 사진 링크와 관제 화면 링크를 넣는다.
  - 사진 링크는 Lambda가 만드는 S3 서명 URL이다. **Lambda 실행 역할의 임시 자격 증명으로 만든 서명 URL은 그 자격 증명이 만료되면 함께 만료된다**(보통 몇 시간). 그래서 사진 링크의 유효 시간은 **1시간**으로 정하고 메일에 "1시간 동안 열림"을 적는다. 그 뒤에는 관제 화면(회원 로그인)에서 사진을 본다. spec의 "예: 7일"은 이 결과로 고쳤다.
- **Alternatives considered**:
  - SES로 HTML 메일(사진 첨부·본문 그림): 발신 도메인 인증, 샌드박스 해제 요청이 필요하다. 후속.
  - 장기 접근 키(IAM 사용자 키)로 7일 서명 URL: 비밀값을 Lambda에 넣어야 해서 원칙 II에 어긋난다.
  - 사진 버킷 공개: spec FR-008에 어긋난다.

## R8. 인프라 위치 (열린 결정, A와 상의 중)

| 비교 | 안 1: A의 `tms-smoke-live` 스택에 추가 (**기본안**) | 안 2: B의 별도 스택 `tms-smoke-alert` |
|---|---|---|
| S3 → 대기열 | S3 알림 직접(R4 기본안) | EventBridge 경유(R4 대안). 버킷의 EventBridge 알림 켜기는 A 스택에서 한 줄 |
| 작업자 권한 `alerts/*` 쓰기 | 같은 스택에서 한 줄 추가 | A 스택을 고쳐야 함 |
| 바꾸는 스택 수 | 1개 | 2개(A 스택 2곳 + 새 스택) |
| 담당·리뷰 | B가 Terraform PR을 쓰고 A가 리뷰·apply, 또는 A가 작성 | B가 소유. A는 자기 스택 변경만 리뷰 |
| 상태·apply 단위 | 시연 인프라 한곳에 모임 | 경고만 따로 끄고 켜기 쉬움 |

- **기본안 1의 이유**: 버킷 알림 설정은 버킷당 하나뿐이고, 작업자 권한도 A 스택에 있다. 어느 안이든 A 스택을 고쳐야 하므로, 한 스택에 모으는 편이 바꾸는 곳이 적다.
- **결정 전 할 일**: A와 상의해 data-model·tasks의 인프라 담당을 확정한다. 코드(작업자, Lambda)와 계약은 어느 안이든 같다.

## R9. 메일 작성 Lambda 코드 위치와 의존성

- **Decision**: `services/smoke-live-alert/`(하는 일 기준 이름, AGENTS.md). Python 3.12, 표준 라이브러리 + boto3만(spec FR-013). Terraform은 `archive_file`로 묶는다(tms-synthetic과 같은 방식).
- **시각 표시**: 기록은 UTC(`...Z`)이고 메일은 한국 시간(UTC+9, 서머타임 없음)으로 바꾼다. `zoneinfo`는 Lambda 런타임에 시간대 데이터가 없을 수 있어 고정 +9시간을 쓴다.

## R10. 비용 (원칙: 새 리소스는 비용 한 줄 이상)

- SNS 이메일: 월 1,000건 무료, 이후 10만 건당 약 $2(대략). 경고는 카메라 3대 × 하루 최대 144통(쿨다운 10분) 상한이고 실제로는 하루 수십 통 이하.
- SQS·Lambda·S3 요청: 하루 수십 건이라 무료 한도 안. 월 $1 미만.
- 합계: 월 $1 미만으로 본다. A의 주간 비용 점검 대상에 넣는다.
