# Contract: 시청 신호와 영상 송출 켜기·끄기

spec FR-016, research R7. 작업자·dashboard-api 라우트(B)와 시연 화면(web-v3 CCTV 탭, A) 사이의 약속이다.

## 흐름

카메라마다 작업자 하나, IVS 채널 하나, 시청 신호 폴더 하나다(2026-12-09, 카메라 3대. 카메라 ID는 [s3-layout.md](s3-layout.md)).

```
시연 페이지 ──GET /api/smoke-live/cameras──▶ 카메라 목록
시연 페이지 ──30초마다 POST /api/smoke-live/viewer {camera}──▶ API ──▶ S3 smoke-live/<camera>/control/viewers/<id>.json
그 카메라의 작업자 ──10초마다 자기 control/viewers/ 확인──▶ 송출 켜기·끄기 결정 ──▶ ffmpeg → 그 카메라의 IVS 채널
시연 페이지 ──GET /api/smoke-live/playback-token?camera=──▶ 그 채널의 재생 주소 + 토큰 ──▶ IVS 플레이어
```

**보고 있는 카메라만 송출한다.** 회원이 카메라 하나를 보고 있으면 그 카메라의 작업자만 송출하고, 나머지 둘은 분석·기록만 한다.

## 카메라 목록

- `GET /api/smoke-live/cameras` → `{"cameras": [{"id": "kooks1", "name": "Tata - Kooksfabriek 1"}, ...]}`. 순서는 API 설정 순서. 화면은 이 목록으로 카메라 선택을 만든다(카메라 ID를 화면 코드에 고정하지 않는다).
- 아래 모든 라우트는 `camera`(카메라 ID)를 받는다. 목록에 없는 값이면 **404** `unknown_camera`.

## 시청 신호

- 페이지를 열 때 무작위 `view_session_id`(UUID)를 만든다. 사용자 이름·이메일을 넣지 않는다.
- 페이지가 **보이는 동안**(브라우저 탭이 숨겨지면 멈춤) 30초마다 보낸다. 처음 열 때, 그리고 **카메라를 바꿀 때** 바로 한 번 보낸다.
- `POST /api/smoke-live/viewer` 본문: `{"view_session_id": "<uuid>", "camera": "kooks1"}`. API는 회원 확인 뒤 `{"view_session_id": "...", "at": "<서버 UTC>"}`를 `smoke-live/<camera>/control/viewers/<id>.json`으로 쓴다.
- 여러 카메라를 동시에 보여 주는 화면(3분할 등)이면 보이는 카메라마다 신호를 보낸다. 신호를 보내는 카메라 수만큼 송출 요금이 붙는다.

## 작업자의 판단 (순수 함수로 구현·테스트)

| 값 | 기본 | 설정 이름 |
|---|---|---|
| 신호 확인 주기 | 10초 | `control.poll_seconds` |
| 시청 중으로 보는 신호 나이 | 90초 이내 | `control.viewer_fresh_seconds` |
| 마지막 신호 뒤 유지 | 180초 | `control.linger_seconds` |
| 한 번 송출 최대 | 4시간 | `control.max_broadcast_seconds` |

- **켜기**: 송출 중이 아니고, 나이가 90초 이내인 신호가 하나라도 있으면.
- **끄기**: 송출 중이고, (마지막 신호 뒤 180초가 지남) 또는 (이번 송출이 4시간을 넘음).
- 4시간으로 꺼진 뒤에도 신호가 계속 오면 다음 확인 때 다시 켠다(ffmpeg를 새로 시작해 메모리·연결 문제를 정리하는 효과).
- 신호 확인이 실패하면(S3 오류) 현재 상태를 유지하되, 실패가 `linger_seconds`보다 오래 이어지면 끈다(비용 안전).
- heartbeat의 `broadcasting`에 현재 상태를 넣는다.

## 재생 토큰

- `GET /api/smoke-live/playback-token?camera=kooks1` → `{"url": "<그 카메라 채널의 IVS 재생 주소>?token=<JWT>", "expires_at": "<UTC>"}`.
- 세 채널은 같은 재생 키 쌍을 쓴다(키 쌍은 리전 단위로 등록되고, 토큰 안의 채널 ARN으로 채널이 정해진다).
- JWT: 헤더 `{"alg": "ES384", "typ": "JWT"}`, 내용 `aws:channel-arn`(그 카메라의 채널 ARN), `aws:access-control-allow-origin`(사이트 도메인), `exp`(지금 + 10분). 서명 비밀키는 SSM `/tms/smoke-live/playback-private-key`. 필드 이름은 IVS 공식 예시 코드를 따른다(research R2).
- 토큰은 재생을 시작할 때만 검사하므로 10분이 지나도 보던 영상은 끊기지 않는다. 페이지를 다시 열면 새 토큰을 받는다.
- 토큰을 로그에 남기지 않는다.

## 화면이 부르는 주기

2026-12-09 A 결정(카메라 3대를 동시에 보여 주므로 요청 수를 줄임).

| 라우트 | 주기 |
|---|---|
| `status` | 카메라마다 2초 |
| `events`, `series` | 카메라마다 5초 |
| `viewer` | 보이는 카메라마다 30초 (위 "시청 신호") |
| `playback-token` | 재생을 시작할 때 |

API는 S3 목록을 2초 캐시하고, 파일 본문은 ETag가 같으면 다시 받지 않으며, 경보 사진 서명 URL은 5분 동안 같은 값을 준다. 주기를 바꿔도 API는 그대로 둔다.

## 페이지 표시 규칙

카메라마다 따로 판단한다(그 카메라의 `status?camera=`).

| 조건 | 표시 |
|---|---|
| heartbeat가 30초 넘게 없음 | "분석 일시 중지" + 마지막 분석 시각, 지난 경보 로그는 그대로 |
| heartbeat 있음, `broadcasting` false | "영상 준비 중" (보통 20초 안에 시작) |
| heartbeat 있음, `broadcasting` true | 영상 재생 |
| 녹화본 재생 모드 (후속, US3) | "녹화본 재생" 표시를 영상 위에 계속 |
