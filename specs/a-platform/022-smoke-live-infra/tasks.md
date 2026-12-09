# Tasks: 연기 라이브 시연 인프라 (독립 스택)

**Input**: `specs/a-platform/022-smoke-live-infra/` 의 spec.md, plan.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: 별도 시험 코드는 없다(인프라 스택). 에이전트는 `terraform fmt -recursive`·`validate`까지, 동작 확인은 사람이 quickstart로 한다.

**사람 작업 표시**: 🧑 = 사람이 실행(apply·키·비밀값·접근 키·AWS 명령). 에이전트는 명령만 안내한다.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이라 동시에 할 수 있음
- **[Story]**: spec.md의 사용자 스토리(US1~US5)

---

## Phase 1: Setup (스택 뼈대)

- [X] T001 스택 폴더와 상태 설정을 만든다: `infra/stacks/tms-smoke-live/backend.tf` (bucket `smokestack-tfstate-952900391026`, key `stacks/tms-smoke-live/terraform.tfstate`, region `ap-northeast-2`, `use_lockfile = true`, `encrypt = true`)
- [X] T002 [P] `infra/stacks/tms-smoke-live/versions.tf`: `required_version = "~> 1.15.0"`, aws `~> 6.0`, provider region `ap-northeast-2`, `default_tags` (`project = "tms"`, `managed_by = "terraform"`, `stack = "tms-smoke-live"`), `data "aws_caller_identity" "current"`
- [X] T003 [P] `infra/stacks/tms-smoke-live/variables.tf`: `playback_public_key`(string, 필수, 설명 "재생 키 쌍 공개 키 PEM, 비밀 아님", `-----BEGIN PUBLIC KEY-----` 포함 검사 validation), `alert_email`(string, 필수, `sensitive = true`), `ivs_budget_usd`(number, 기본 50)

---

## Phase 2: Foundational (모든 스토리가 쓰는 자원)

- [X] T004 `infra/stacks/tms-smoke-live/bucket.tf`: `locals { bucket_name = "smokestack-vision-live-${account_id}", prefix = "smoke-live/" }`, `aws_s3_bucket.live`, 공개 접근 차단 4개 true, 소유권 `BucketOwnerEnforced`, SSE `AES256`. **버전 관리 자원 없음**(같은 파일을 초 단위로 덮어씀, R6)
- [X] T005 `infra/stacks/tms-smoke-live/channel.tf`: `aws_ivs_channel.live` (`name = "tms-smoke-live"`, `type = "BASIC"`, `latency_mode = "LOW"`, `authorized = true`, `recording_configuration_arn` 넣지 않음). **`data "aws_ivs_stream_key"`는 쓰지 않는다**(송출 키가 상태에 남지 않게, R3) — 주석으로 이유를 적는다

**Checkpoint**: 버킷·채널이 정해져 스토리별 권한·설정을 붙일 수 있다.

---

## Phase 3: User Story 1 - 작업자가 기록을 정해진 곳에만 올린다 (P1) 🎯 MVP

**Goal**: 작업자 전용 사용자가 4개 경로에만 쓰고, 시청 신호만 읽고, 송출 키 하나만 읽는다.

**Independent Test**: quickstart §4 — status 쓰기 성공, 지우기·viewers 쓰기·원본 버킷 접근 거부, viewers 목록 성공.

- [X] T006 [US1] `infra/stacks/tms-smoke-live/worker.tf`: `aws_iam_user.worker` (`name = "tms-smoke-live-worker"`), **`aws_iam_access_key` 만들지 않음**(R7) — 주석에 "접근 키는 사람이 발급, 90일 교체"
- [X] T007 [US1] 같은 파일에 `data "aws_iam_policy_document" "worker"` + `aws_iam_user_policy` (`name = "tms-smoke-live-worker"`): data-model §3 작업자 표 그대로 — `WriteRecords` `s3:PutObject` on `${bucket_arn}/smoke-live/status/*`, `runs/*`, `events/*`, `snapshots/*` / `ListViewers` `s3:ListBucket` on 버킷, 조건 `StringLike s3:prefix = ["smoke-live/control/viewers/*", "smoke-live/control/viewers/"]` / `ReadViewers` `s3:GetObject` on `.../smoke-live/control/viewers/*` / `ReadStreamKey` `ssm:GetParameter` on `arn:aws:ssm:ap-northeast-2:${account}:parameter/tms/smoke-live/ivs-stream-key` / `DecryptStreamKey` `kms:Decrypt` on `arn:aws:kms:ap-northeast-2:${account}:key/*`, 조건 `kms:ViaService = ssm.ap-northeast-2.amazonaws.com`, `ForAnyValue:StringEquals kms:ResourceAliases = alias/aws/ssm` (`tms-app/iam.tf`와 같은 모양). Delete·IVS·다른 버킷 문장 없음
- [X] T008 [US1] 주석으로 `events/`는 B 요청 목록에 없었으나 계약(`s3-layout.md`)에 있어 포함했다고 적는다(`worker.tf` 문장 위)

**Checkpoint**: 작업자 권한 완성(apply 뒤 사람이 확인).

---

## Phase 4: User Story 2 - 회원만 분석 영상을 볼 수 있다 (P1)

**Goal**: 비공개 채널 + 재생 공개 키 등록. 서명 출입증만 재생.

**Independent Test**: quickstart §5 — 시험 송출 `LIVE`, 토큰 없이 403, 서명 토큰으로 재생.

- [X] T009 [US2] `infra/stacks/tms-smoke-live/channel.tf`에 `aws_ivs_playback_key_pair.live` (`name = "tms-smoke-live-playback"`, `public_key = var.playback_public_key`) 추가. 비밀 키는 스택에 없다는 주석(R4)

---

## Phase 5: User Story 3 - 사이트 API가 기록을 읽고 시청 신호를 쓴다 (P1)

**Goal**: 기존 `tms-app-server` 역할에 별도 인라인 정책 + 설정값 5개를 환경 변수 경로에.

**Independent Test**: plan에서 역할 자체 변경 없음, apply 뒤 API 배포 시 `SMOKE_LIVE_*` 5개 환경 변수, 기록 읽기·viewers 쓰기·비밀 키 읽기 성공.

- [X] T010 [P] [US3] `infra/stacks/tms-smoke-live/api_access.tf`: `data "aws_iam_role" "app_server" { name = "tms-app-server" }`, `data "aws_iam_policy_document" "api"` — data-model §3 API 표 그대로: `ListRecords` `s3:ListBucket` on 버킷, 조건 `StringLike s3:prefix = ["smoke-live/*", "smoke-live/"]` / `ReadRecords` `s3:GetObject` on `.../smoke-live/*` / `WriteViewers` `s3:PutObject` on `.../smoke-live/control/viewers/*` / `ReadPlaybackKey` `ssm:GetParameter` on `parameter/tms/smoke-live/playback-private-key`. `aws_iam_role_policy.api` (`name = "tms-smoke-live-api"`, `role = data.aws_iam_role.app_server.id`). 머리 주석: 016 `tms-rag/agent_access.tf`와 같은 방식, `tms-app` 정책과 따로 관리되어 서로 덮어쓰지 않음, 복호화·`/tms/app/*` 읽기는 기존 정책에 있음(R1)
- [X] T011 [P] [US3] `infra/stacks/tms-smoke-live/config.tf`: `aws_ssm_parameter` String 5개 — `/tms/app/config/smoke-live-bucket` = 버킷 이름, `smoke-live-prefix` = `"smoke-live/"`, `smoke-live-channel-arn` = 채널 ARN, `smoke-live-playback-url` = 채널 `playback_url`, `smoke-live-playback-key-param` = `"/tms/smoke-live/playback-private-key"`. 각 `description`에 "(022)". 머리 주석: 서버가 배포 때 `/tms/app/config/*`를 `<대문자, - → _>` 환경 변수로 넣음(`tms-app/server-user-data.sh`), 비밀값은 여기 두지 않음(R2)

---

## Phase 6: User Story 4 - 오래된 사진과 시청 신호는 저절로 지워진다 (P2)

**Goal**: 수명 주기 규칙 두 개만.

**Independent Test**: plan의 수명 주기 규칙이 두 개(사진 30일, viewers 1일)뿐이고 원본 버킷 변화 없음.

- [X] T012 [US4] `infra/stacks/tms-smoke-live/bucket.tf`에 `aws_s3_bucket_lifecycle_configuration.live`: 규칙 `snapshots-30d` (filter prefix `smoke-live/snapshots/`, expiration 30일), `viewers-1d` (prefix `smoke-live/control/viewers/`, expiration 1일), 둘 다 `abort_incomplete_multipart_upload` 1일. 다른 규칙 없음

---

## Phase 7: User Story 5 - 영상 비용이 상한을 넘기 전에 알 수 있다 (P2)

**Goal**: IVS 전용 월 예산 $50, 80%·100% 메일.

**Independent Test**: plan의 예산이 서비스 필터 하나·알림 두 개.

- [X] T013 [US5] `infra/stacks/tms-smoke-live/budget.tf`: `aws_budgets_budget.ivs` (`name = "tms-smoke-live-ivs"`, `budget_type = "COST"`, `limit_amount = tostring(var.ivs_budget_usd)`, `USD`, `MONTHLY`, `cost_filter { name = "Service", values = ["Amazon Interactive Video Service"] }`, `cost_types { include_credit = false, include_refund = false }`, `notification` ACTUAL `GREATER_THAN` 80·100 `PERCENTAGE` → `[var.alert_email]`). 주석: 서비스 이름은 첫 송출 다음 날 Cost Explorer로 확인(R8)

---

## Phase 8: Polish & 마무리

- [X] T014 [P] `infra/stacks/tms-smoke-live/outputs.tf`: `channel_arn`, `ingest_url` (`"rtmps://${aws_ivs_channel.live.ingest_endpoint}:443/app/"`), `playback_url`, `bucket`, `worker_user`. 송출 키·비밀 키 출력 없음(FR-012)
- [X] T015 [P] `infra/stacks/tms-smoke-live/README.md`: 무엇·왜(독립 스택 이유), 만드는 것 표, 사람 작업 순서(quickstart 요약 + 링크), 하지 않는 것, B에게 줄 것
- [X] T016 `AGENTS.md` 저장소 구조 트리에 `tms-smoke-live/` 한 줄 (`# 연기 라이브 시연(B 105): IVS 비공개 채널 + 기록 버킷 + 작업자 사용자 + 서버 역할 추가 정책 + 설정값 + IVS 예산 (022)`), S3 경로 규칙에 `smokestack-vision-live-952900391026` 한 줄(원본 버킷과 따로, `smoke-live/` 아래 B 계약 경로, 사진 30일·시청 신호 1일 수명 주기, 작업자 사용자만 기록 쓰기)
- [X] T017 `infra/stacks/tms-smoke-live`에서 `/mnt/c/terraform/terraform.exe init -backend=false` → `fmt -recursive` → `validate` (에이전트). `.terraform.lock.hcl`을 남기고 `.terraform/`은 커밋하지 않는다
- [X] T018 비밀값 점검: 스택·spec 폴더에 키 값·이메일·`BEGIN .*PRIVATE` 문자열이 없음을 grep으로 확인(SC-006)
- [X] T019 🧑 quickstart §0~§1: 키 쌍 만들기, PowerShell `terraform plan` — `0 to change, 0 to destroy`인지 확인(SC-001) 후 `apply`
- [X] T020 🧑 quickstart §2~§3: SSM SecureString 2개 등록, 작업자 접근 키 발급·전달
- [ ] T021 🧑 quickstart §4~§5: 작업자 권한 시험, 시험 송출·비공개 재생 확인(SC-002·SC-003) — 2026-12-07 §4 권한 시험 8건 통과(쓰기 2·목록·송출 키 읽기 성공, 지우기·viewers 쓰기·원본 버킷·재생 비밀 키 거부). §5 송출 시험은 B의 첫 송출 때 함께 확인
- [ ] T022 🧑 B에게 `channel_arn`·`ingest_url`·`bucket` 전달, 설정은 환경 변수 `SMOKE_LIVE_*` 5개로 감·`events/` 포함 확인 요청(contracts/smoke-live-infra-interface.md 링크). 이슈 #118에 설정 경로 변경 코멘트(초안 먼저)
- [ ] T023 🧑 B의 API 배포 뒤 quickstart §6~§7: 환경 변수·기존 화면 동작(SC-004), 예산 서비스 이름 확인

## Phase 9: 카메라 3대 (2026-12-09, #136, spec 105 T059)

- [X] T024 `variables.tf`: `cameras`(id·name 목록, 순서 = 화면 순서, id 영문 소문자·숫자 검사, `kooks1` 필수), `ivs_budget_usd` 기본 150
- [X] T025 `channel.tf`: 채널 `for_each = local.cameras`, `kooks1`은 이름 `tms-smoke-live` 유지 + `moved { from = aws_ivs_channel.live, to = …["kooks1"] }`
- [X] T026 `bucket.tf`: `local.cameras`·카메라별 권한 경로 locals, 수명 주기 카메라마다 2개(`dynamic "rule"`)
- [X] T027 `worker.tf`·`live_users.tf`·`api_access.tf`: 쓰기·시청 신호·송출 키 권한을 카메라 자리 `*`로(`smoke-live/*/status/*` 등), 팀원 그룹 IVS 보기를 세 채널로. 처음엔 카메라마다 나열했으나 작업자 인라인 정책 2,048바이트 한도를 넘어 바꿈(12-09)
- [X] T028 `config.tf`: `smoke-live-channel-arn`·`smoke-live-playback-url` → `smoke-live-cameras`(카메라 순서대로 직접 이은 JSON), `outputs.tf`: `channels`·`stream_key_params` 지도
- [X] T029 `fmt -recursive`·`validate`, spec·interface·quickstart §9·README 반영
- [X] T030 🧑 quickstart §9 ①: plan(기존 채널 변경 없음 확인) → apply — 12-09 1차 apply에서 작업자 인라인 정책 2,048바이트 초과로 그 정책만 실패 → 카메라 자리 `*`로 바꿔 2차 apply 완료. 채널 3개·`smoke-live-cameras`(순서 kooks1·kooks2·hoogovens67)·예산 $150 확인
- [ ] T031 🧑 quickstart §9 ②: 송출 키 3개 SSM, PR #130 머지 뒤 옛 자리 삭제 — 12-09 송출 키 3개 등록 완료(버전 1). 옛 자리 삭제만 남음
- [ ] T032 🧑 quickstart §9 ③④: API 확인, B에게 송출 주소(세 카메라 같음)·송출 키 SSM 이름 3개 전달

---

## Dependencies & Execution Order

- **Setup (T001~T003)** → **Foundational (T004~T005)** → 스토리 단계 → Polish.
- US1(T006~T008), US2(T009), US3(T010~T011), US4(T012), US5(T013)는 Foundational 뒤 서로 독립. 단 T009는 T005와 같은 파일, T012는 T004와 같은 파일이라 순서대로.
- T014는 T005·T004 이름을 쓰므로 그 뒤. T017은 모든 `.tf` 뒤. T019~T023은 사람이 T017·T018 뒤에.

### Parallel Example

```text
T002, T003 (versions.tf, variables.tf)
T010, T011 (api_access.tf, config.tf) — US3 안에서
T014, T015 (outputs.tf, README.md)
```

## Implementation Strategy

1. **MVP = Phase 1~5 + T014·T017** (US1~US3): 작업자 기록 + 비공개 영상 + API 권한 — 이것만 있으면 B가 시험을 시작할 수 있다.
2. US4(수명 주기)·US5(예산)는 같은 apply에 넣는다(작고 위험 없음). 한 번의 apply로 끝내는 것이 사람 부담이 적다.
3. 커밋 단위: ① spec 문서(spec·plan·research·data-model·contracts·quickstart·tasks·checklist) ② 스택 코드 + lock ③ AGENTS.md. `.specify/feature.json`은 커밋하지 않는다.
