# Implementation Plan: 굴뚝 연기 라이브 경고 이메일

**Branch**: 미정 (GitHub 이슈에서 사람이 만든다) | **Date**: 2026-12-10 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/b-collection/106-smoke-live-alert/spec.md`

## Summary

spec 105의 라이브 작업자가 진행 중인 연기 이벤트를 프레임마다 보다가, **지속 10초 이상 + 최대 면적 1% 이상**이 되는 순간 경고를 판정한다. 카메라별 쿨다운 10분을 거쳐 보낼 경고만 `smoke-live/<camera>/alerts/<event_file>.json`에 한 번 쓴다. 이 파일의 S3 알림이 SQS 대기열을 거쳐 경고 메일 Lambda를 부르고, Lambda가 메일을 만들어 SNS 토픽의 이메일 구독자에게 보낸다. 실패분은 DLQ에 남고 운영 알림으로 알린다. 화면용 `events/` 기록과 그 규칙은 바꾸지 않는다.

판정을 작업자에서 하는 이유는 research R1, 경로·중복 방지는 R3·R6, 사진 링크 1시간은 R7, 인프라 위치(열린 결정)는 R8.

## Technical Context

**Language/Version**: Python 3.12 (작업자: 기존 `smoke-video-analysis` 가상환경, Lambda: `python3.12` 런타임), Terraform `~> 1.15.0`, AWS provider `~> 6.0`

**Primary Dependencies**: 작업자는 기존 의존성 그대로(새 패키지 없음). Lambda는 표준 라이브러리 + boto3(spec FR-013).

**Storage**: S3 `smokestack-vision-live-952900391026`(spec 022 버킷)의 `smoke-live/<camera>/alerts/`, `alerts-sent/`, `snapshots/<…>_alert.jpg`. 작업자 쿨다운 상태는 메모리.

**Testing**: pytest. 작업자는 기존 `tests/test_live_*.py`에 추가. Lambda는 boto3 클라이언트를 가짜 객체로 바꿔 끼우는 단위 테스트(외부 모의 패키지 없이). 끝까지 확인은 quickstart §3~5.

**Target Platform**: 작업자는 Windows 작업자 PC(기존), Lambda는 AWS 서울 리전.

**Project Type**: 기존 작업자 확장 + 이벤트 처리 Lambda 1개 + Terraform 리소스.

**Performance Goals**: 경고 조건을 넘은 순간부터 메일함 도착까지 95%가 2분 안(SC-001). 작업자 분석 속도(카메라당 1.8fps 이상, spec 105 SC-010)는 떨어지지 않는다(프레임당 비교 몇 번 추가).

**Constraints**: 작업자 권한 추가는 `alerts/*` 쓰기 하나(FR-011). 이메일 주소는 `TF_VAR_*`로만(FR-012). `reserved_concurrent_executions` 쓰지 않음(AGENTS.md). apply는 사람.

**Scale/Scope**: 카메라 3대, 경고는 카메라당 하루 최대 144통(쿨다운 상한), 실제는 하루 수십 통 이하. 받는 사람 1명에서 시작.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 확인 | 결과 |
|---|---|---|
| I. 수집 연속성 | TMS 수집·원본 버킷을 건드리지 않는다. 연기 기록 버킷에 경로 두 개를 더할 뿐, 기존 경로를 지우거나 덮어쓰지 않는다. `alerts-sent/`에 수명 주기를 두지 않는다. | 통과 |
| II. 비밀값 비공개 | 이메일 주소는 `TF_VAR_smoke_alert_email`, 문서·코드·로그·기록에 쓰지 않는다. 사진 링크는 임시 자격 증명 서명 URL(1시간), 장기 키를 만들지 않는다(R7). 작업자 설정의 비밀값 검사가 `[alert]`에도 적용된다. | 통과 |
| III. 코드로 만들고 적용은 사람이 | 대기열·Lambda·토픽·알림·권한 모두 Terraform. 에이전트는 `fmt`·`validate`·`plan`까지. 권한 목록은 아래 "IAM 권한"에 적었다. | 통과 |
| IV. 데이터 계약 우선 | 경고 기록·메일 형식을 contracts/에 먼저 정했다. spec 105의 `events/` 계약(`schema_version` 1)은 바꾸지 않고, s3-layout.md에 경로 두 줄만 추가한다. 이 기록은 Bronze→Silver 계약이 아니라 B 안의 계약이라 C 리뷰 대상이 아니다. 화면(D·A)은 이 경로를 읽지 않는다. | 통과 |
| V. 같은 조건의 정직한 비교 | 모델 비교가 없다. 기준값은 결과를 보기 전에 정했고(10초·1%·10분), 첫 24시간 결과로 바꿀 때 근거를 남긴다(SC-006). | 해당 적음, 통과 |
| VI. 설명 가능한 결과 | 경고 기록과 메일에 모델·conf·경고 기준·이벤트 ID를 남겨 어떤 기준으로 나간 경고인지 따라갈 수 있다. | 통과 |
| 운영 제약: 비용 한 줄 | 월 $1 미만(research R10). | 통과 |
| 운영 제약: 외부 패키지 | 추가 없음. | 통과 |

**Post-design 재확인 (Phase 1 뒤)**: data-model·contracts가 위 판단을 바꾸지 않는다. 남은 주의점 하나: 인프라를 B 별도 스택으로 하면(R8 안 2) A 스택도 고쳐야 하므로 A 리뷰가 두 PR에 필요하다. 위반은 없다.

## 설계

### 작업자 (`smoke-video-analysis`)

| 파일 | 바뀌는 것 |
|---|---|
| `src/live_config.py` | `DEFAULTS["alert"] = {"enabled": False, "min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}` + 값 범위 검사 |
| `src/live_alert.py` (새 파일) | `AlertGate`: 이벤트별 상태(시작, 최대 면적, 최고 신뢰도, 판정 여부)와 카메라 쿨다운 상태(data-model §2·§3). 입력은 (이벤트 번호, 프레임 시각, 면적, 신뢰도), 출력은 "없음 / 보냄(추가 건수) / 셈". 시각·업로드와 무관한 순수 로직 |
| `src/live_records.py` | `alert_key(eid)`, `alert_snapshot_key(eid)`, `alert_record(...)`(contracts/alert-record.md) |
| `src/live_worker.py` | `LiveSession.handle`: `confirmed`에서 `AlertGate`에 이벤트 등록, `frame`에서 갱신·판정 → "보냄"이면 경고 사진 예약 + `alerts/` 기록 업로드 + 로그 `[경고]`, `ended`에서 상태 지움 |
| `config/live_worker.example.toml` | `[alert]` 예시 |

- 경고 사진은 확정 사진과 같은 방식(바로 다음 프레임 결과로 그림)으로 `snapshots/<event_file>_alert.jpg`에 올린다. 기록의 `snapshot`은 사진 업로드 여부와 상관없이 경로를 적고, 사진이 늦으면 Lambda가 "없음"으로 처리한다.
- 업로드는 기존 `UploadPump`(실패 시 로컬 대기열) 그대로.

### 경고 메일 Lambda (`services/smoke-live-alert/`)

```
services/smoke-live-alert/
├── lambda_handler.py     # SQS 이벤트 → S3 알림 레코드 → 처리 (batch 1)
├── alert_mail.py         # 경고 기록 → (제목, 본문). 순수 함수, 시간대 +9 고정
├── README.md             # 재처리 방법, 환경 변수
└── tests/
    ├── test_alert_mail.py
    └── test_handler.py   # 가짜 s3·sns 클라이언트
```

처리 순서(레코드 하나):

1. 객체 키에서 `smoke-live/<camera>/`와 `<event_file>`을 얻는다. `alerts/…json`이 아니면 무시.
2. `alerts-sent/<event_file>.json`이 있으면 끝(중복, research R6).
3. 경고 기록을 읽고 `schema_version`을 확인(모르면 예외 → 재시도 → DLQ).
4. 사진이 있으면(`HeadObject`) 1시간 서명 URL, 없으면 "없음".
5. 제목·본문을 만들어 SNS에 발행.
6. `alerts-sent/<event_file>.json`을 쓴다.

환경 변수: `BUCKET`, `TOPIC_ARN`, `DASHBOARD_URL`(비밀 아님), `PHOTO_URL_SECONDS=3600`. 로그에는 경고 ID·카메라·처리 결과만 남긴다(메일 본문·서명 URL은 찍지 않음).

### 인프라 (기본안: A의 `infra/stacks/tms-smoke-live/`에 추가, R8)

| 리소스 | 내용 |
|---|---|
| `aws_sns_topic.smoke_alerts` + 이메일 구독 | `tms-smoke-live-alerts`, `var.smoke_alert_email`(`TF_VAR_smoke_alert_email`, sensitive) |
| `aws_sqs_queue.alert` / `.alert_dlq` | 표준, SSE, 가시성 제한 = Lambda 제한 × 6, 재드라이브 3회, DLQ 14일 |
| 대기열 정책 | 이 버킷의 S3만 `SendMessage`(조건 `aws:SourceArn`, `aws:SourceAccount`) |
| `aws_s3_bucket_notification.live` | 카메라 목록(`var.cameras`, 기본 3개)마다 `smoke-live/<camera>/alerts/` + `.json` → 대기열. 버킷당 하나뿐인 리소스 |
| Lambda + 로그 그룹(14일) + 이벤트 소스 매핑 | `tms-smoke-live-alert`, python3.12, 128MB, 제한 30초, batch 1, 최대 동시 2 |
| 알람 2개 | DLQ 메시지 ≥ 1, Lambda `Errors` ≥ 1 → 운영 토픽 `tms-collector-alerts`(data 소스로 참조) |
| 작업자 정책 | `WriteRecords`에 `smoke-live/*/alerts/*` 한 줄 추가 |

**IAM 권한 (원칙 III)**

| 주체 | 권한 | 범위 | 이유 |
|---|---|---|---|
| 작업자 사용자 | `s3:PutObject` | `smoke-live/*/alerts/*` | 경고 기록 쓰기 (경고 사진은 기존 `snapshots/*` 권한) |
| Lambda 역할 | `s3:GetObject` | `smoke-live/*/alerts/*`, `smoke-live/*/alerts-sent/*`, `smoke-live/*/snapshots/*` | 기록 읽기, 보낸 표시 확인, 사진 확인·서명 |
| Lambda 역할 | `s3:PutObject` | `smoke-live/*/alerts-sent/*` | 보낸 표시 |
| Lambda 역할 | `s3:ListBucket` | 버킷, 접두어 `smoke-live/*/alerts-sent/*` 조건 | 표시가 없을 때 403 대신 404를 받기 위해 |
| Lambda 역할 | `sns:Publish` | `tms-smoke-live-alerts`만 | 메일 발송 |
| Lambda 역할 | `sqs:ReceiveMessage`, `DeleteMessage`, `GetQueueAttributes` | 경고 대기열만 | 이벤트 소스 매핑 |
| Lambda 역할 | `logs:CreateLogStream`, `PutLogEvents` | 자기 로그 그룹 | 로그 |

지우기 권한은 누구에게도 주지 않는다. 시험 기록 정리는 사람이 한다.

**안 2(B 별도 스택 `infra/stacks/tms-smoke-alert/`)로 정해지면**: S3 알림 대신 EventBridge 규칙(`smoke-live/*/alerts/*.json` 와일드카드)으로 대기열에 보내고, A 스택에는 (1) 버킷 EventBridge 알림 켜기, (2) 작업자 정책 한 줄만 고친다. Lambda 코드·계약·작업자는 같다.

### 비용

월 $1 미만(research R10). SNS 이메일 무료 한도(월 1,000건, 대략) 안.

## Project Structure

### Documentation (this feature)

```text
specs/b-collection/106-smoke-live-alert/
├── spec.md
├── plan.md              # 이 파일
├── research.md          # R1~R10
├── data-model.md        # 경고 기준, 이벤트·쿨다운 상태, 경고 기록, 보낸 표시
├── quickstart.md        # 단위 테스트 → 로컬 → AWS 시험 → 실패 경로 → 24시간 운영
├── contracts/
│   ├── alert-record.md  # alerts/·alerts-sent/ 경로와 JSON
│   └── alert-email.md   # 메일 제목·본문
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks에서 만듦
```

### Source Code (repository root)

```text
smoke-video-analysis/
├── src/
│   ├── live_alert.py          # 새 파일: AlertGate
│   ├── live_config.py         # [alert] 기본값·검사
│   ├── live_records.py        # alert_key, alert_snapshot_key, alert_record
│   └── live_worker.py         # LiveSession에 경고 판정 연결
├── config/live_worker.example.toml
└── tests/
    ├── test_live_alert.py     # 새 파일
    ├── test_live_config.py
    ├── test_live_records.py
    └── test_live_worker.py

services/smoke-live-alert/     # 새 폴더: 경고 메일 Lambda
├── lambda_handler.py
├── alert_mail.py
├── README.md
└── tests/

infra/stacks/tms-smoke-live/   # 기본안. 안 2면 infra/stacks/tms-smoke-alert/ 새 스택
├── alert.tf                   # 새 파일: 토픽, 대기열, Lambda, 알림, 알람
├── worker.tf                  # alerts/* 한 줄
└── variables.tf               # smoke_alert_email, cameras, dashboard_url

specs/b-collection/105-smoke-live-relay/contracts/s3-layout.md  # 경로 두 줄 추가
AGENTS.md                      # 저장소 구조에 services/smoke-live-alert/ 한 줄 (A에게 요청)
```

**Structure Decision**: 판정은 기존 작업자 안에 새 모듈 하나로 넣고(순수 로직이라 단독 테스트), 메일은 `services/` 아래 새 Lambda 폴더(다른 Lambda와 같은 배치)로 둔다. 인프라는 R8 결정 전까지 기본안 경로로 적는다.

## 열린 결정

| 결정 | 기본안 | 누가 | 언제까지 |
|---|---|---|---|
| 인프라 위치 (R8) | A의 `tms-smoke-live` 스택에 추가, B가 Terraform PR 작성 | A·B | `/speckit-tasks` 전 |
| 관제 화면 주소(`DASHBOARD_URL`) | web-v3 CCTV 탭 주소 | A 확인 | 인프라 PR 전 |
| 받는 사람 | B 한 명 | B | apply 전 |

## Complexity Tracking

> Constitution Check 위반 없음. 비워 둔다.
