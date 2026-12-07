# Data Model: 연기 라이브 시연 인프라 (022)

데이터 형식(기록 JSON)은 B의 계약(`specs/b-collection/105-smoke-live-relay/contracts/`)이 정한다. 여기서는 이 스택이 만드는 **자원·경로·권한**을 정리한다.

## 1. 자원

| 자원 | 이름 | 핵심 설정 |
|---|---|---|
| IVS 채널 | `tms-smoke-live` | BASIC · LOW · authorized · 녹화 없음 |
| IVS 재생 키 쌍(공개 키) | `tms-smoke-live-playback` | 공개 키 PEM = 변수 `playback_public_key` |
| S3 버킷 | `smokestack-vision-live-952900391026` | 공개 차단 · BucketOwnerEnforced · SSE-S3 · 버전 관리 없음 |
| S3 수명 주기 | — | `smoke-live/snapshots/` 30일 · `smoke-live/control/viewers/` 1일 |
| IAM 사용자 | `tms-smoke-live-worker` | 인라인 정책 `tms-smoke-live-worker`, 접근 키 없음(사람이 발급) |
| IAM 인라인 정책(기존 역할) | `tms-smoke-live-api` on `tms-app-server` | 아래 §3 |
| SSM String ×5 | `/tms/app/config/smoke-live-*` | 아래 §4 |
| Budgets | `tms-smoke-live-ivs` | 월 $50 · Service = Amazon Interactive Video Service · 80%·100% |

사람이 만드는 것(스택 밖): SSM SecureString 2개, 재생 키 쌍 파일, 작업자 접근 키.

## 2. 버킷 경로 (B 계약 그대로, 접두어 `smoke-live/`)

| 경로 | 쓰는 쪽 | 읽는 쪽 | 보관 |
|---|---|---|---|
| `status/latest.json` | 작업자 | API | 덮어씀 |
| `runs/<run_id>/run.json`, `runs/<run_id>/series/<YYYYMMDDTHHMM>.jsonl` | 작업자 | API | 보관 |
| `events/<event_file>.json` | 작업자 | API | 보관 |
| `snapshots/<event_file>.jpg` | 작업자 | API(서명 URL) | 30일 |
| `control/viewers/<view_session_id>.json` | API | 작업자 | 1일 |

## 3. 권한

### 작업자 `tms-smoke-live-worker`

| Sid | 동작 | 대상 | 조건 |
|---|---|---|---|
| WriteRecords | `s3:PutObject` | `…/smoke-live/status/*`, `runs/*`, `events/*`, `snapshots/*` | — |
| ListViewers | `s3:ListBucket` | 버킷 | `s3:prefix` = `smoke-live/control/viewers/*` |
| ReadViewers | `s3:GetObject` | `…/smoke-live/control/viewers/*` | — |
| ReadStreamKey | `ssm:GetParameter` | `parameter/tms/smoke-live/ivs-stream-key` | — |
| DecryptStreamKey | `kms:Decrypt` | `key/*` | ViaService ssm, ResourceAliases `alias/aws/ssm` |

없음: Delete, 다른 버킷, IVS 관리, 다른 SSM.

### API 서버 `tms-app-server` + 정책 `tms-smoke-live-api`

| Sid | 동작 | 대상 | 조건 |
|---|---|---|---|
| ListRecords | `s3:ListBucket` | 버킷 | `s3:prefix` = `smoke-live/*` |
| ReadRecords | `s3:GetObject` | `…/smoke-live/*` | — |
| WriteViewers | `s3:PutObject` | `…/smoke-live/control/viewers/*` | — |
| ReadPlaybackKey | `ssm:GetParameter` | `parameter/tms/smoke-live/playback-private-key` | — |

기존 정책에 이미 있음: `/tms/app/*` 읽기, `alias/aws/ssm` 복호화.

## 4. SSM

| 이름 | 종류 | 만든 쪽 | 값 | API 환경 변수 |
|---|---|---|---|---|
| `/tms/app/config/smoke-live-bucket` | String | 스택 | 버킷 이름 | `SMOKE_LIVE_BUCKET` |
| `/tms/app/config/smoke-live-prefix` | String | 스택 | `smoke-live/` | `SMOKE_LIVE_PREFIX` |
| `/tms/app/config/smoke-live-channel-arn` | String | 스택 | 채널 ARN | `SMOKE_LIVE_CHANNEL_ARN` |
| `/tms/app/config/smoke-live-playback-url` | String | 스택 | 채널 재생 주소 | `SMOKE_LIVE_PLAYBACK_URL` |
| `/tms/app/config/smoke-live-playback-key-param` | String | 스택 | `/tms/smoke-live/playback-private-key` (이름) | `SMOKE_LIVE_PLAYBACK_KEY_PARAM` |
| `/tms/smoke-live/ivs-stream-key` | SecureString | **사람** | 송출 키 | — (작업자만) |
| `/tms/smoke-live/playback-private-key` | SecureString | **사람** | 재생 비밀 키 PEM | — (API가 이름으로 읽음) |

## 5. 변수·출력

| 변수 | 형 | 기본 | 설명 |
|---|---|---|---|
| `playback_public_key` | string | 없음(필수) | 재생 키 쌍 공개 키 PEM. 비밀 아님 |
| `alert_email` | string | 없음(필수) | 예산 알림 메일. `TF_VAR_alert_email`로 |
| `ivs_budget_usd` | number | 50 | 영상 월 예산 |

| 출력 | 값 | 받는 사람 |
|---|---|---|
| `channel_arn` | 채널 ARN | B(작업자), 키 등록 명령 |
| `ingest_url` | `rtmps://<ingest_endpoint>:443/app/` | B(작업자) |
| `playback_url` | 재생 주소 | A(화면 확인) |
| `bucket` | 버킷 이름 | B |
| `worker_user` | `tms-smoke-live-worker` | 접근 키 발급 명령 |

송출 키·비밀 키는 출력하지 않는다.
