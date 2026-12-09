# Contract: 연기 라이브 인프라가 B(작업자·API)에게 주는 것

022(A)가 만들고 105(B)의 작업자·API가 쓰는 약속이다. 기록 형식과 경로 의미는 B의 `contracts/s3-layout.md`·`live-records.md`·`streaming-control.md`가 정하고, 이 문서는 **어디에·어떤 이름으로·어떤 권한으로** 주는지만 정한다.

## 작업자(B의 PC)

| 항목 | 값 | 받는 방법 |
|---|---|---|
| AWS 자격 | IAM 사용자 `tms-smoke-live-worker`의 접근 키 | A가 발급해 B에게 따로 전달(메신저·저장소에 남기지 않음). 작업자 PC의 AWS 프로필에만 |
| 기록 버킷 | `smokestack-vision-live-952900391026` | 고정 |
| 카메라 | `kooks1`, `kooks2`, `hoogovens67` (스택 변수 `cameras`, 순서 = 화면 순서) | 고정. 늘리면 A가 목록에 한 줄 |
| 기록 접두어 | `smoke-live/<camera>/` | 카메라마다 |
| 쓰기 가능 경로 | `smoke-live/<camera>/status/*`, `runs/*`, `events/*`, `snapshots/*` (권한은 카메라 자리 `*`) | — |
| 읽기 가능 경로 | `smoke-live/<camera>/control/viewers/*` (목록·읽기) | — |
| 송출 주소 | 출력 `channels.<camera>.ingest_url` (`rtmps://…:443/app/`) — 계정 단위라 세 카메라가 **같다**. 채널은 송출 키로 구분된다 | A가 apply 뒤 전달 |
| 송출 키 | SSM SecureString `/tms/smoke-live/ivs-stream-key/<camera>` — 카메라마다 다름 | 작업자가 실행 중 `GetParameter(WithDecryption=True)` |

작업자는 지우기 권한이 없다. 같은 이름으로 다시 올리면 덮어쓴다(중복 없음은 B 계약의 파일 이름 규칙으로 보장).

## API (dashboard-api, B 작성·A 리뷰)

| 환경 변수 | 값 | 출처 |
|---|---|---|
| `SMOKE_LIVE_BUCKET` | `smokestack-vision-live-952900391026` | `/tms/app/config/smoke-live-bucket` |
| `SMOKE_LIVE_PREFIX` | `smoke-live/` (카메라 경로는 API가 `<camera>/`를 붙인다) | `/tms/app/config/smoke-live-prefix` |
| `SMOKE_LIVE_CAMERAS` | JSON `{"kooks1": {"name", "channel_arn", "playback_url"}, ...}` — 키 순서 = 화면 순서. `channel_arn`은 JWT `aws:channel-arn`, `playback_url`(`…m3u8`)에 토큰을 `?token=`으로 붙인다 | `/tms/app/config/smoke-live-cameras` |
| `SMOKE_LIVE_PLAYBACK_KEY_PARAM` | `/tms/smoke-live/playback-private-key` (비밀 키의 SSM 이름) | `/tms/app/config/smoke-live-playback-key-param` |

- 환경 변수는 **API 배포 때** 채워진다(`server-user-data.sh`가 `/tms/app/config/*`를 읽음). 스택 apply 뒤 첫 배포 전에는 없다 — 라우트는 값이 없으면 503(준비 안 됨)으로 답한다.
- 서명 비밀 키는 환경 변수에 넣지 않는다. 라우트가 `SMOKE_LIVE_PLAYBACK_KEY_PARAM` 이름으로 `GetParameter(WithDecryption=True)`해 프로세스 안에 캐시한다. 로그에 키·토큰을 쓰지 않는다.
- 권한: `smoke-live/*` 목록·읽기, 카메라마다 `smoke-live/<camera>/control/viewers/*` 쓰기, 비밀 키 1개 읽기. 그 밖의 쓰기는 거부된다.
- 2026-12-09 카메라 3대로 `SMOKE_LIVE_CHANNEL_ARN`·`SMOKE_LIVE_PLAYBACK_URL`이 `SMOKE_LIVE_CAMERAS`로 바뀌었다(옛 SSM 2개는 지움).
- 재생 토큰: ES384 JWT, 내용 `aws:channel-arn`, `aws:access-control-allow-origin`(사이트 도메인), `exp`. 서명은 기존 `pyjwt[crypto]`.

## 바꾸는 규칙

- 경로를 늘리거나 바꾸면(B 계약 개정) 이 문서와 권한 범위를 같이 바꾼다. B가 A에게 알린다.
- 환경 변수 이름을 바꾸면 SSM 이름도 같이 바뀐다(이름 규칙이 자동 변환이라). A가 B에게 알린다.
