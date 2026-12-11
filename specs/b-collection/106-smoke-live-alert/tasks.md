---
description: "106 굴뚝 연기 라이브 경고 이메일 작업 목록"
---

# Tasks: 굴뚝 연기 라이브 경고 이메일

**Input**: `specs/b-collection/106-smoke-live-alert/` (spec.md, plan.md, research.md, data-model.md, contracts/, quickstart.md)

**Tests**: `pytest`를 쓴다(plan). 순수 로직(경고 판정·쿨다운, 기록 만들기, 메일 작성, Lambda 처리 순서)은 **테스트를 먼저 쓰고 실패를 확인한 뒤** 구현한다. 실제 S3·SQS·SNS 연결은 [quickstart.md](quickstart.md)의 수동 확인으로 한다.

**Organization**: 사용자 스토리별 단계. US1(경고 메일, P1), US2(카메라별 쿨다운, P1), US3(실패 알림, P2). US1은 쿨다운 없이(첫 경고는 늘 보냄) 끝까지 동작하고, US2가 쿨다운을 더한다. **최소 완료(MVP)는 Phase 1~4**: 의미 있는 연기가 생기면 메일이 오고, 메일이 넘치지 않는다.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이고 선행 작업이 없어 병렬 가능
- **[Story]**: US1(경고 메일), US2(쿨다운), US3(실패 알림)
- 🧑 **사람이 하는 작업**(실행, 확인, 팀 협의, apply, 콘솔 작업, push). 에이전트는 실행하지 않는다.
- ⏸ **R8 대기**: 인프라 위치(research R8)가 정해지기 전에는 시작하지 않는다. 아래 경로는 기본안(A의 `infra/stacks/tms-smoke-live/`) 기준이다. 안 2(B 별도 스택)로 정해지면 T020~T023을 `infra/stacks/tms-smoke-alert/` 새 스택과 EventBridge 규칙으로 바꾸고, A 스택에는 버킷 EventBridge 알림 켜기와 작업자 정책 한 줄만 남긴다.
- **B 코드는 사용자가 직접 입력한다**: 에이전트는 채팅에 초안(테스트 먼저, 한국어 줄 주석)을 주고, 사용자가 입력·실행한다.

## 경로

- 작업자 코드: `smoke-video-analysis/`(`src/`, `tests/`, `config/`, `scripts/`)
- 경고 메일 Lambda: `services/smoke-live-alert/`
- 인프라(기본안): `infra/stacks/tms-smoke-live/`
- 커밋하지 않음: `config/live_worker*.toml`(예시 제외), 이메일 주소, 영상·프레임·사진, AWS 키
- **Ultralytics를 import하는 스크립트**(`scripts/run_live_worker.py`)는 spec 104 T008 팀 결정 전까지 커밋하지 않는다(spec 105와 같음). `src/live_alert.py`는 Ultralytics를 import하지 않게 만든다.

---

## Phase 1: Setup · 준비와 협의

**Purpose**: 인프라 위치와 받는 사람을 정하고 폴더를 만든다.

- [x] T001 🧑 GitHub 이슈 "106 굴뚝 연기 라이브 경고 이메일"을 만들고 Development → "Create a branch"로 브랜치를 만든다. spec 106 문서를 그 브랜치에서 커밋한다.
- [ ] T002 🧑 A와 인프라 위치를 정한다(research R8 표: 안 1 A의 `tms-smoke-live`에 추가 / 안 2 B의 별도 스택). 결과를 `specs/b-collection/106-smoke-live-alert/plan.md`의 "열린 결정" 표와 research R8에 적고, 안 2면 이 문서의 T020~T023 경로를 고친다. **T020~T025의 선행 작업.**
- [ ] T003 [P] 🧑 A에게 관제 화면 주소(web-v3 CCTV 탭, Lambda `DASHBOARD_URL`)를 받고, 받는 사람을 정한다(처음엔 B 한 명). 주소는 비밀이 아니라 plan에 적고, 이메일 주소는 적지 않는다.
- [x] T004 [P] `services/smoke-live-alert/` 폴더와 `services/smoke-live-alert/tests/`, `services/smoke-live-alert/README.md` 틀(목적, 환경 변수 `BUCKET`·`TOPIC_ARN`·`DASHBOARD_URL`·`PHOTO_URL_SECONDS`, 테스트 명령)을 만든다.

---

## Phase 2: Foundational · 설정과 기록 형식

**Purpose**: 모든 스토리가 쓰는 `[alert]` 설정과 경고 기록 형식. 이 단계가 끝나야 US1~US3을 시작한다.

- [x] T005 [P] `smoke-video-analysis/tests/test_live_config.py`에 테스트를 먼저 추가한다: `[alert]`가 없으면 기본값 `{"enabled": False, "min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}`, 그리고 data-model §1의 검사 "`min_duration_s` > 0", "0 < `min_max_area_pct` ≤ 100 (화면 대비 %)", "`cooldown_min` ≥ 0 (0이면 쿨다운 없음)"을 어기면 `ConfigError`, 모르는 키(`[alert] email = ...`)도 `ConfigError`. 실패를 확인한다.
- [x] T006 `smoke-video-analysis/src/live_config.py`의 `DEFAULTS`에 `"alert"`를 추가하고 `parse_config`에 T005의 범위 검사를 넣는다. T005 통과.
- [x] T007 [P] `smoke-video-analysis/tests/test_live_records.py`에 테스트를 먼저 추가한다: `alert_key("r#7") == "alerts/r_7.json"`, `alert_snapshot_key("r#7") == "snapshots/r_7_alert.jpg"`, `alert_record(...)`가 [contracts/alert-record.md](contracts/alert-record.md) 예시와 같은 필드·반올림(`duration_s` 소수 1자리, `max_area` 2자리, `conf_max` 3자리)·`"type": "alert"`·`schema_version` 1을 갖고, 사진이 없으면 `snapshot`이 `null`. 실패를 확인한다.
- [x] T008 `smoke-video-analysis/src/live_records.py`에 `alert_key`, `alert_snapshot_key`, `alert_record(run_id, n, camera, source, start, t, max_area, conf_max, suppressed, time_source, model, rule, snapshot = True)`를 추가한다. T007 통과.
- [x] T009 [P] `smoke-video-analysis/config/live_worker.example.toml`에 `[alert]` 표(`enabled = false`, `min_duration_s = 10.0`, `min_max_area_pct = 1.0`, `cooldown_min = 10.0`)와 한 줄 설명을 추가한다.
- [x] T010 [P] `specs/b-collection/105-smoke-live-relay/contracts/s3-layout.md`의 경로 트리와 표에 `alerts/`(작업자 씀, Lambda 읽음, 보관)와 `alerts-sent/`(Lambda 씀·읽음, 보관) 두 줄, 경고 사진 `snapshots/<event_file>_alert.jpg`를 추가하고 spec 106 링크를 단다.

**Checkpoint**: 설정과 기록 형식이 준비됐다.

---

## Phase 3: User Story 1 - 의미 있는 연기가 생기면 이메일을 받는다 (Priority: P1) 🎯 MVP

**Goal**: 진행 중인 이벤트가 지속 10초 이상 + 최대 면적 1% 이상이 되는 순간 경고 기록이 한 번 올라가고, 2분 안에 메일이 한 통 온다(쿨다운은 US2).

**Independent Test**: quickstart §3(로컬에서 `alerts/`·경고 사진 생성)과 §4(시험 경고 기록 → 메일 1통, 같은 파일 다시 올려도 메일 없음).

### 작업자: 경고 판정

- [x] T011 [P] [US1] `smoke-video-analysis/tests/test_live_alert.py`를 새로 만들어 테스트를 먼저 쓴다(쿨다운 0으로): 지속 9.5초·면적 5% → 경고 없음, 지속 12초·면적 0.8% → 없음, 지속 10초·면적 1.0% → 경고 1번(경계 포함), 조건을 넘은 뒤 프레임이 더 와도 그 이벤트는 다시 경고하지 않음, 최대 면적은 확정 순간 면적부터 시작해 이후 최댓값(data-model §2, research R2), 이벤트 종료 뒤 상태가 지워짐, 모르는 이벤트 번호의 프레임은 무시. 실패를 확인한다.
- [x] T012 [US1] `smoke-video-analysis/src/live_alert.py`를 새로 만들어 `AlertGate(min_duration_s, min_max_area_pct, cooldown_min)`의 이벤트 상태 부분을 구현한다: `start(n, t_start, area, conf)`, `update(n, t, area, conf) -> None 또는 판정 정보 dict(start, t, duration, max_area, conf_max, suppressed)`, `end(n)`. 시각·업로드·Ultralytics와 무관한 순수 로직. 이 단계에서는 판정되면 늘 "보냄"(`suppressed = 0`). T011 통과.
- [x] T013 [US1] `smoke-video-analysis/tests/test_live_worker.py`에 테스트를 먼저 추가한다: 경고를 켠 `LiveSession`에 확정 → 프레임(지속 10초·면적 2%) → 종료를 넣으면 `alerts/<event_file>.json`이 한 번 올라가고 경고 사진이 예약되며(`snapshots/<event_file>_alert.jpg`), `events/` 기록은 경고를 끈 경우와 같다(spec FR-003). 경고를 끄면(`enabled = false`) `alerts/`에 아무것도 올라가지 않는다. 실패를 확인한다.
- [x] T014 [US1] `smoke-video-analysis/src/live_worker.py`의 `LiveSession`에 `alert`(설정 dict, 기본 None)와 `camera`·`source`를 받게 하고, `handle`의 `confirmed`에서 `gate.start`, `frame`에서 `gate.update` → 판정이면 경고 사진 예약 + `alert_record`를 `self.send.put_json(alert_key(...))` + 로그 `[경고] <alert_at> <event_id> 지속 N초 최대 X%`, `ended`에서 `gate.end`를 부른다. 경고 사진은 확정 사진과 같은 방식(바로 다음 프레임 결과)으로 찍되 키만 `alert_snapshot_key`로. T013 통과.
- [x] T015 [US1] `smoke-video-analysis/scripts/run_live_worker.py`에서 `cfg["alert"]`, 카메라 ID(`upload.prefix`의 마지막 부분), `source.name`을 `LiveSession`에 넘긴다(커밋은 spec 104 T008 결정 뒤). 🧑 quickstart §3을 녹화본으로 실행해 로컬 `alerts/`·경고 사진을 확인한다.

### 경고 메일 Lambda

- [x] T016 [P] [US1] `services/smoke-live-alert/tests/test_alert_mail.py`에 테스트를 먼저 쓴다: [contracts/alert-email.md](contracts/alert-email.md) 예시 기록으로 만든 제목·본문이 계약과 같다(제목 `[연기 경고] <source> HH:MM`, 100자 이하), UTC → 한국 시간 +9시간(자정 넘김 포함), `suppressed_since_last`가 0이면 그 줄 없음, 사진 URL이 None이면 `사진: 없음 (관제 화면에서 확인)`, `DASHBOARD_URL`이 비면 관제 화면 줄 없음, 발송 시각이 `alert_at`보다 5분 넘게 늦으면 지연 문구. 실패를 확인한다.
- [x] T017 [US1] `services/smoke-live-alert/alert_mail.py`에 `build_mail(record, photo_url, dashboard_url, now) -> (subject, body)`를 구현한다. 표준 라이브러리만, 시간대는 고정 +9시간(research R9). T016 통과.
- [x] T018 [P] [US1] `services/smoke-live-alert/tests/test_handler.py`에 가짜 s3·sns 객체로 테스트를 먼저 쓴다(plan "처리 순서" 1~6): `smoke-live/kooks2/alerts/x_1.json` 키에서 카메라·파일 이름을 얻음, `alerts/…json`이 아닌 키는 무시, `alerts-sent/x_1.json`이 있으면 발행하지 않음, 모르는 `schema_version`이면 예외, 사진이 있으면 `ExpiresIn = 3600` 서명 URL·없으면 None, 발행 **뒤에** `alerts-sent/x_1.json`(`alert_id`, `sent_at`, `message_id`)을 씀, SQS 메시지 본문의 S3 알림을 풀어 키를 URL 디코딩함. 실패를 확인한다.
- [x] T019 [US1] `services/smoke-live-alert/lambda_handler.py`를 구현한다: `handler(event, context)`, boto3 클라이언트는 핸들러 밖 전역, 환경 변수 `BUCKET`·`TOPIC_ARN`·`DASHBOARD_URL`·`PHOTO_URL_SECONDS`, 로그에는 경고 ID·카메라·결과(sent/duplicate/ignored)만(메일 본문·서명 URL은 찍지 않음). 실패는 예외로 올려 SQS가 다시 보내게 한다. T018 통과.

### 인프라 (⏸ R8 대기, 기본안 기준)

- [ ] T020 [US1] ⏸ `infra/stacks/tms-smoke-live/variables.tf`에 `smoke_alert_email`(sensitive, `TF_VAR_smoke_alert_email`로 전달, description에 "파일에 쓰지 않음"), `cameras`(기본 `["kooks1", "kooks2", "hoogovens67"]`), `dashboard_url`을 추가하고, 새 파일 `infra/stacks/tms-smoke-live/alert.tf`에 SNS 토픽 `tms-smoke-live-alerts` + 이메일 구독을 만든다.
- [ ] T021 [US1] ⏸ `infra/stacks/tms-smoke-live/alert.tf`에 SQS `tms-smoke-live-alert`(SSE, 가시성 제한 = Lambda 제한 30초 × 6 = 180초, 재드라이브 `maxReceiveCount = 3`)와 DLQ `tms-smoke-live-alert-dlq`(14일), 이 버킷의 S3만 `SendMessage`하게 하는 대기열 정책(`aws:SourceArn`, `aws:SourceAccount`), `aws_s3_bucket_notification`(`var.cameras`마다 `smoke-live/<camera>/alerts/` + `.json` → 대기열, research R4)을 추가한다. 버킷에 알림 설정이 이미 있는지 먼저 확인한다(버킷당 하나뿐).
- [ ] T022 [US1] ⏸ `infra/stacks/tms-smoke-live/alert.tf`에 `archive_file`(`services/smoke-live-alert/lambda_handler.py`, `alert_mail.py`), 로그 그룹(14일), Lambda 역할·정책(plan "IAM 권한" 표 그대로: `alerts/*`·`alerts-sent/*`·`snapshots/*` 읽기, `alerts-sent/*` 쓰기, `alerts-sent/` 접두어 조건 `ListBucket`, 토픽 하나 `sns:Publish`, 대기열 하나 수신·삭제·속성, 자기 로그), Lambda `tms-smoke-live-alert`(python3.12, 128MB, 30초, `reserved_concurrent_executions` 없음), 이벤트 소스 매핑(`batch_size = 1`, `scaling_config.maximum_concurrency = 2`)을 추가한다.
- [ ] T023 [US1] ⏸ `infra/stacks/tms-smoke-live/worker.tf`의 `WriteRecords`에 경고 경로 한 줄을 추가한다. 실제 apply된 경로 형식(카메라별 `smoke-live/*/…` 또는 `${local.prefix}…`)을 먼저 확인하고 같은 형식으로 쓴다(plan 확인 사항).
- [ ] T024 [US1] `infra/stacks/tms-smoke-live/`에서 `terraform fmt -recursive`, `terraform validate`, `terraform plan`(추가만, `0 to destroy`)을 실행해 결과를 공유한다. `README.md`에 `TF_VAR_smoke_alert_email` 설정과 구독 확인 순서를 추가한다.
- [ ] T025 🧑 [US1] A(또는 B)가 결과를 보고 `apply`한다. 받는 사람이 구독 확인 메일을 승인한다. quickstart §4로 시험 경고 → 메일 1통(SC-001), 같은 파일 다시 올림 → 메일 없음(SC-002)을 확인하고 시험 파일을 콘솔에서 지운다.

**Checkpoint**: 쿨다운 없이 경고 메일이 끝까지 동작한다.

---

## Phase 4: User Story 2 - 같은 카메라의 경고가 몰려도 메일이 넘치지 않는다 (Priority: P1)

**Goal**: 카메라마다 10분에 메일 최대 1통, 그사이 경고는 다음 메일에 "추가 N건"으로.

**Independent Test**: 한 카메라에서 10분 안에 경고 조건을 넘는 이벤트 3번 → 기록 1개, 쿨다운 뒤 다음 기록의 `suppressed_since_last = 2`(SC-003).

- [x] T026 [P] [US2] `smoke-video-analysis/tests/test_live_alert.py`에 쿨다운 테스트를 먼저 추가한다(data-model §3 규칙): 10분 안에 판정 3번 → 첫 번째만 "보냄", 나머지 "셈", 쿨다운 뒤 첫 판정은 "보냄"이고 `suppressed = 2`, 그 뒤 0으로 돌아감, 경계(`t − last_sent_at` = 600초)는 "보냄", `cooldown_min = 0`이면 모두 "보냄", `AlertGate` 두 개(카메라 둘)는 서로 영향 없음, 기준 시각은 경고 시각(프레임 시각). 실패를 확인한다.
- [x] T027 [US2] `smoke-video-analysis/src/live_alert.py`의 `AlertGate`에 카메라 쿨다운 상태(`last_sent_at`, `suppressed`)를 더해, `update`가 "보냄"일 때만 판정 정보를 돌려주고 "셈"이면 None + `suppressed += 1`로 바꾼다. T026 통과, T011 유지.
- [x] T028 [US2] `smoke-video-analysis/tests/test_live_worker.py`에 테스트를 먼저 추가하고 통과시킨다: 쿨다운 안의 두 번째 경고는 `alerts/`에 올라가지 않고 로그 `[경고-생략] … (쿨다운, 누적 N건)`만 남으며, 다음에 올라가는 기록의 `suppressed_since_last`가 맞다. 필요하면 `smoke-video-analysis/src/live_worker.py`의 로그를 고친다.
- [x] T029 🧑 [US2] 녹화본을 이어 붙여 10분 안에 경고 3번이 나는 입력으로 quickstart §3을 다시 실행해 기록 1개·추가 건수를 확인한다(SC-003).

**Checkpoint**: MVP 완료. 메일이 오고, 넘치지 않는다.

---

## Phase 5: User Story 3 - 경고가 전달되지 않으면 알 수 있다 (Priority: P2)

**Goal**: 메일 작성이 계속 실패하면 DLQ에 남고 운영 알림이 온다.

**Independent Test**: quickstart §5(`schema_version` 99 시험 기록 → 3번 실패 → DLQ 1개 → 10분 안에 운영 알림, SC-005).

- [ ] T030 [US3] ⏸ `infra/stacks/tms-smoke-live/alert.tf`에 운영 토픽 `tms-collector-alerts`를 data 소스로 참조하고, 알람 두 개(DLQ `ApproximateNumberOfMessagesVisible` 최대값 ≥ 1, 5분 / Lambda `Errors` 합 ≥ 1, 5분, `treat_missing_data = "notBreaching"`, 알람·복구 모두 운영 토픽)를 추가한다(tms-synthetic DLQ 알람과 같은 방식). `terraform fmt`·`validate`·`plan` 결과를 공유한다.
- [ ] T031 [P] [US3] `services/smoke-live-alert/README.md`에 실패분 재처리 방법(원인 확인 → 고침 → SQS 콘솔 "DLQ 재드라이브" → 확인 후 시험 기록 삭제는 사람이)을 적는다.
- [ ] T032 🧑 [US3] apply 뒤 quickstart §5를 실행해 DLQ 메시지와 운영 알림 메일을 확인하고, 재드라이브 후 시험 기록을 지운다(SC-005).

**Checkpoint**: 모든 스토리가 동작한다.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T033 [P] 🧑 A에게 `AGENTS.md` 저장소 구조 갱신을 요청한다: `services/smoke-live-alert/` 한 줄, `tms-smoke-live` 스택 설명에 경고 대기열·Lambda·토픽 추가(안 2면 새 스택 한 줄), 연기 라이브 버킷 설명에 `alerts/`·`alerts-sent/` 경로.
- [ ] T034 [P] 저장소에 이메일 주소·자격 증명·프레임·사진이 없는지 확인한다(SC-007): `git diff --cached`와 `git grep -n "@" -- specs/b-collection/106-smoke-live-alert services/smoke-live-alert infra/stacks/tms-smoke-live`로 주소가 없는지 본다.
- [ ] T035 🧑 카메라 3대 작업자 설정(`config/live_worker_<camera>.toml`, 커밋하지 않음)에 `[alert] enabled = true`를 켜고 24시간 운영한다. 카메라별 메일 수와 사진으로 본 진짜 연기 비율을 `specs/b-collection/106-smoke-live-alert/results/first-day.md`에 적고, 기준값(10초·1%·10분)을 유지할지 바꿀지 결정을 남긴다(SC-006).
- [ ] T036 🧑 `specs/b-collection/106-smoke-live-alert/quickstart.md` 전체를 한 번 더 확인하고, PR을 연다(본문에 `Closes #<이슈번호>`, 리뷰어 A). Ultralytics를 import하는 `scripts/run_live_worker.py` 변경은 spec 104 T008 결정 전까지 PR에 넣지 않는다.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: 바로 시작. **T002(인프라 위치)가 T020~T025·T030의 선행**이다.
- **Foundational (Phase 2)**: Setup 뒤. US1~US3 모두의 선행(설정·기록 형식).
- **US1 (Phase 3)**: Phase 2 뒤. 작업자(T011~T015)와 Lambda(T016~T019)는 서로 독립이라 병렬 가능. 인프라(T020~T024)는 T002와 T019 뒤(`archive_file`이 Lambda 파일을 묶음). T025는 모두 뒤.
- **US2 (Phase 4)**: T012(`AlertGate` 이벤트 부분)와 T014 뒤. AWS가 없어도 작업자 테스트로 끝낼 수 있다.
- **US3 (Phase 5)**: T021(대기열)·T022(Lambda) 뒤.
- **Polish (Phase 6)**: 원하는 스토리가 끝난 뒤. T035는 T025·T027 뒤.

### Within Each User Story

- 테스트를 먼저 쓰고 실패를 확인한 뒤 구현한다.
- 순수 로직(`live_alert.py`, `alert_mail.py`) → 연결(`live_worker.py`, `lambda_handler.py`) → 인프라 → 사람 확인.

### Parallel Opportunities

- Phase 1: T003, T004 동시.
- Phase 2: T005·T007·T009·T010 동시(다른 파일). T006은 T005 뒤, T008은 T007 뒤.
- US1: 작업자 줄(T011 → T012 → T013 → T014 → T015)과 Lambda 줄(T016 → T017, T018 → T019)을 동시에. T016과 T018은 서로 다른 파일이라 동시.
- US2의 T026은 US1의 Lambda·인프라 작업과 동시에 가능(작업자 테스트 파일만 씀).

---

## Parallel Example: User Story 1

```text
# 작업자 줄과 Lambda 줄을 동시에 시작:
Task: "T011 tests/test_live_alert.py — 경계(10초·1%)·이벤트당 1번 테스트"
Task: "T016 services/smoke-live-alert/tests/test_alert_mail.py — 제목·본문·한국 시간 테스트"
Task: "T018 services/smoke-live-alert/tests/test_handler.py — 처리 순서·중복 표시 테스트"
```

---

## Implementation Strategy

### MVP First (Phase 1~4)

1. Phase 1: 이슈·브랜치, **A와 인프라 위치 결정**, 받는 사람.
2. Phase 2: `[alert]` 설정, 경고 기록 형식, 경로 계약.
3. Phase 3(US1): 작업자 판정 + Lambda를 테스트로 끝낸 뒤, 인프라 plan → apply → 시험 메일.
4. Phase 4(US2): 쿨다운을 작업자에 더하고 녹화본으로 확인.
5. **멈추고 확인**: quickstart §3·§4로 메일이 오고 넘치지 않는지 본다.

### Incremental Delivery

1. 인프라 결정이 늦어지면 Phase 2 → US1 작업자·Lambda(T011~T019) → US2(T026~T029)를 먼저 끝낸다. 모두 AWS 없이 테스트로 확인된다.
2. 인프라가 정해지면 T020~T025 → 시험 메일.
3. US3(T030~T032)로 실패 알림을 더한다.
4. 24시간 운영(T035)으로 기준값을 다시 정한다.

---

## Notes

- [P] = 다른 파일, 선행 작업 없음.
- 각 구현 작업은 바로 앞의 테스트 작업이 통과하면 끝이다.
- 경고 기준값을 바꿀 때는 작업자 설정만 바꾸고, 바꾼 이유를 T035 결과 문서에 남긴다.
- 에이전트는 `terraform apply`, `git push`, 브랜치 작업을 하지 않는다.
