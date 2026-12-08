# Contract: 시청 신호와 영상 송출 켜기·끄기

spec FR-016, research R7. 작업자·dashboard-api 라우트(B)와 시연 화면(web-v3 CCTV 탭, A) 사이의 약속이다.

## 흐름

```
시연 페이지 ──30초마다 POST /api/smoke-live/viewer──▶ API ──▶ S3 control/viewers/<id>.json
작업자 ──10초마다 control/viewers/ 확인──▶ 송출 켜기·끄기 결정 ──▶ ffmpeg → IVS
시연 페이지 ──GET /api/smoke-live/playback-token──▶ 재생 주소 + 토큰 ──▶ IVS 플레이어
```

## 시청 신호

- 페이지를 열 때 무작위 `view_session_id`(UUID)를 만든다. 사용자 이름·이메일을 넣지 않는다.
- 페이지가 **보이는 동안**(브라우저 탭이 숨겨지면 멈춤) 30초마다 보낸다. 처음 열 때 바로 한 번 보낸다.
- `POST /api/smoke-live/viewer` 본문: `{"view_session_id": "<uuid>"}`. API는 회원 확인 뒤 `{"view_session_id": "...", "at": "<서버 UTC>"}`를 `control/viewers/<id>.json`으로 쓴다.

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

- `GET /api/smoke-live/playback-token` → `{"url": "<IVS 재생 주소>?token=<JWT>", "expires_at": "<UTC>"}`.
- JWT: 헤더 `{"alg": "ES384", "typ": "JWT"}`, 내용 `aws:channel-arn`(채널 ARN), `aws:access-control-allow-origin`(사이트 도메인), `exp`(지금 + 10분). 서명 비밀키는 SSM `/tms/smoke-live/playback-private-key`. 필드 이름은 IVS 공식 예시 코드를 따른다(research R2).
- 토큰은 재생을 시작할 때만 검사하므로 10분이 지나도 보던 영상은 끊기지 않는다. 페이지를 다시 열면 새 토큰을 받는다.
- 토큰을 로그에 남기지 않는다.

## 페이지 표시 규칙

| 조건 | 표시 |
|---|---|
| heartbeat가 30초 넘게 없음 | "분석 일시 중지" + 마지막 분석 시각, 지난 경보 로그는 그대로 |
| heartbeat 있음, `broadcasting` false | "영상 준비 중" (보통 20초 안에 시작) |
| heartbeat 있음, `broadcasting` true | 영상 재생 |
| 녹화본 재생 모드 (후속, US3) | "녹화본 재생" 표시를 영상 위에 계속 |
