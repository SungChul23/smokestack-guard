# tms-smoke-live — 연기 라이브 시연 인프라 (spec 022)

B의 연기 라이브 시연([spec 105](../../../specs/b-collection/105-smoke-live-relay/))에 필요한 AWS 자원을 만드는 **독립 스택**이다. 설계와 근거는 [specs/a-platform/022-smoke-live-infra/](../../../specs/a-platform/022-smoke-live-infra/)에 있다.

## 왜 독립 스택인가

API 서버를 만든 `tms-app`은 화면 배포 설정의 최신본이 아직 머지되지 않은 브랜치(#106)에만 있다. main 기준으로 `tms-app`을 적용하면 화면 배포 권한이 옛 저장소로 되돌아간다. 그래서 기존 스택을 고치지 않고, 이 스택이 기존 역할 `tms-app-server`에 **자기 정책만 따로** 붙인다(016 `tms-rag`와 같은 방식).

## 만드는 것

| 파일 | 자원 |
|---|---|
| `variables.tf` | 카메라 목록 `cameras`(2026-12-09: `kooks1`·`kooks2`·`hoogovens67`) — 아래 채널·경로·권한·설정이 모두 이 목록에서 나온다 |
| `channel.tf` | 카메라마다 IVS 채널(BASIC·LOW·비공개 재생·녹화 없음, `kooks1`은 기존 `tms-smoke-live`), 재생 공개 키 하나 |
| `bucket.tf` | 기록 버킷 `smokestack-vision-live-<계정>`(공개 차단·SSE-S3·버전 관리 없음), 카메라마다 수명 주기(사진 30일·시청 신호 1일) |
| `worker.tf` | 작업자 사용자 `tms-smoke-live-worker` + 정책(카메라마다 4개 경로 쓰기·viewers 읽기·송출 키 읽기, 지우기 없음) |
| `live_users.tf` | 팀원 그룹 `tms-smoke-live-users`(기본 `de-ai-08`): 이 채널 IVS 보기·송출 멈추기, 기록 경로 읽기·작업자 4개 경로 쓰기, 송출 키 읽기. 채널 만들기·지우기·재생 비밀 키 없음 |
| `api_access.tf` | `tms-app-server`에 붙이는 정책 `tms-smoke-live-api`(기록 읽기·viewers 쓰기·재생 비밀 키 읽기) |
| `config.tf` | SSM String `/tms/app/config/smoke-live-*` 4개(`smoke-live-cameras` JSON 포함) → API 배포 때 환경 변수 `SMOKE_LIVE_*` |
| `budget.tf` | IVS 월 예산 `tms-smoke-live-ivs` $150, 80%·100% 메일 |

**만들지 않는 것(사람이)**: 재생 키 쌍, SSM SecureString `/tms/smoke-live/ivs-stream-key/<camera>`·`/tms/smoke-live/playback-private-key`, 작업자 접근 키. 송출 키는 데이터 소스로 읽지 않아 상태 파일에도 없다.

**카메라 늘리기·줄이기**: `variables.tf`의 `cameras`에 한 줄 → plan·apply → 송출 키 SSM 등록(quickstart §9 ②). `kooks1`은 기존 채널을 이어 쓰므로 빼지 않는다.

## 사람 작업 순서

자세한 명령은 [quickstart.md](../../../specs/a-platform/022-smoke-live-infra/quickstart.md).

1. 재생 키 쌍 만들기(openssl, 저장소 밖)
2. PowerShell: `$env:TF_VAR_alert_email`, `$env:TF_VAR_playback_public_key` 설정 → `terraform init` → `plan`(추가만, `0 to change, 0 to destroy`) → `apply`
3. SSM 비밀값 2개 등록(값을 화면에 띄우지 않고), 비밀 키 파일 삭제
4. 작업자 접근 키 발급 → B에게 따로 전달(90일 교체)
5. 작업자 권한 시험, 시험 송출·비공개 재생 확인
6. B에게 `channel_arn`·`ingest_url`·`bucket` 전달
7. (2026-12-09 카메라 3대) quickstart §9: apply → #130 머지 → 송출 키 3개 → 송출 주소 3개 전달
8. (2026-12-11 경고 메일, B spec 106 · #149) `alert.tf`: PowerShell에서 `$env:TF_VAR_smoke_alert_email`(받는 사람, 파일에 쓰지 않음)도 설정 → `terraform init`(archive 프로바이더) → `plan` → `apply` → 받는 사람이 구독 확인 메일 승인 → B가 시험 경고(specs/b-collection/106-smoke-live-alert/quickstart.md). 주소를 비우면 구독 없이 나머지만 만든다

## B에게 주는 약속

[contracts/smoke-live-infra-interface.md](../../../specs/a-platform/022-smoke-live-infra/contracts/smoke-live-infra-interface.md). 경로를 바꾸면 이 스택의 권한 범위도 같이 바꾼다.
