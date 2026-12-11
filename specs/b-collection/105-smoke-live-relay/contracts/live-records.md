# Contract: 실시간 연기 분석 기록 (schema_version 1)

작업자(B)가 쓰고 dashboard-api(B가 라우트 추가)와 시연 화면(web-v3 CCTV 탭, A)이 읽는 기록의 형식이다. 필드의 뜻은 [data-model.md](../data-model.md), 저장 위치는 [s3-layout.md](s3-layout.md).

## 바꾸는 규칙

- 필드를 **추가**하는 것은 `schema_version`을 그대로 두고 할 수 있다. 읽는 쪽은 모르는 필드를 무시한다.
- 필드의 뜻·단위를 바꾸거나 지우면 `schema_version`을 올리고 화면 담당(A)에게 PR로 알린다(원칙 IV).
- 읽는 쪽은 이 문서에 없는 필드를 화면에 쓰지 않는다.

## 단위

| 값 | 단위 |
|---|---|
| 시각 | UTC ISO 8601 문자열, 밀리초, 끝에 `Z` |
| 면적 | 화면 대비 % (0~100), 소수 둘째 자리 |
| 좌표 | 화면 비율 0~1, 소수 넷째 자리 |
| 신뢰도 | 0~1, 소수 셋째 자리 |
| 시간 길이 | 초, 소수 첫째 자리 |

## run.json

```json
{
  "schema_version": 1,
  "type": "run",
  "run_id": "lab-pc-20261207T013353Z",
  "started_at": "2026-12-07T01:33:53.000Z",
  "worker": "lab-pc",
  "source": "frissewind-kooks1",
  "model": {"name": "S07", "task": "seg", "weights": "ijmond_seg_s07_neg300/best.pt", "conf": 0.15, "imgsz": 640},
  "rules": {"fps": 2, "n_on": 3, "m_off": 4, "thr_on": 0.01, "max_gap": 10},
  "video": {"width": 1280, "height": 720, "fps": 30, "bitrate_kbps": 2500}
}
```

## status/latest.json (heartbeat)

```json
{
  "schema_version": 1,
  "type": "heartbeat",
  "run_id": "lab-pc-20261207T013353Z",
  "at": "2026-12-07T01:40:00.120Z",
  "last_frame_at": "2026-12-07T01:39:28.450Z",
  "lag_seconds": 31.7,
  "time_source": "stream",
  "area": 2.35,
  "active": true,
  "event_id": "lab-pc-20261207T013353Z#3",
  "broadcasting": true,
  "model_name": "S07"
}
```

판단 규칙(사이트): 지금 − `at` > 30초 → "분석 일시 중지". `broadcasting`이 false인데 시청 중이면 "영상 준비 중".

## events/<event_file>.json

`event_file`은 `event_id`의 `#`을 `_`로 바꾼 것.

확정 순간:
```json
{
  "schema_version": 1,
  "type": "event",
  "state": "confirmed",
  "event_id": "lab-pc-20261207T013353Z#3",
  "run_id": "lab-pc-20261207T013353Z",
  "start_at": "2026-12-07T01:39:26.450Z",
  "confirmed_at": "2026-12-07T01:39:27.450Z",
  "area_at_confirm": 1.74,
  "n_masks_at_confirm": 3,
  "conf_max_at_confirm": 0.612,
  "snapshot": "snapshots/lab-pc-20261207T013353Z_3.jpg",
  "time_source": "stream",
  "model": {"name": "S07", "conf": 0.15},
  "rules": {"fps": 2, "n_on": 3, "m_off": 4}
}
```

종료 순간(같은 파일을 덮어씀, 위 필드에 더해):
```json
{
  "state": "ended",
  "end_at": "2026-12-07T01:39:35.450Z",
  "duration_s": 9.0,
  "max_area": 9.63,
  "mean_area": 4.19,
  "area_integral": 33.56,
  "peak_at": "2026-12-07T01:39:32.450Z",
  "growth_rate": 1.32,
  "ended_by": "off"
}
```
`ended_by`: `off` | `gap` | `stopped`.

## runs/<run_id>/series/<YYYYMMDDTHHMM>.jsonl

한 줄에 분석 프레임 하나(0.5초마다), 그 분의 줄을 모두 담는다.
```json
{"at": "2026-12-07T01:39:27.450Z", "area": 1.74, "n": 3, "conf_max": 0.612, "active": true, "event_id": "lab-pc-20261207T013353Z#3", "boxes": [[0.4412, 0.6120, 0.0820, 0.1010]], "polys": [[[0.40, 0.56], [0.48, 0.56], [0.47, 0.66]]]}
```
연기가 없으면 `"n": 0, "boxes": [], "polys": []`, `event_id`는 `null`.

## API가 화면에 주는 형식 (D 제안)

API는 위 파일 내용을 그대로 넘긴다(B가 구현, 화면 요구가 있으면 A와 정해 필드를 더한다).

**카메라 3대(2026-12-09)**: 기록 파일 형식은 그대로이고, 카메라마다 경로가 나뉜다([s3-layout.md](s3-layout.md)). 라우트는 모두 `camera`(카메라 ID)를 받고, 모르는 카메라면 404 `unknown_camera`. 응답에 `camera`를 더한다(필드 추가라 `schema_version` 그대로).

| 라우트 | 내용 |
|---|---|
| `GET /api/smoke-live/cameras` | `{"cameras": [{"id", "name"}, ...]}` 카메라 목록(API 설정 순서) |
| `GET /api/smoke-live/status?camera=` | 그 카메라의 `status/latest.json` + 서버가 계산한 `paused`(30초 규칙) + `camera` + `viewers`(지금 보는 화면 수 = 그 카메라 `control/viewers/`에서 60초 안에 고친 신호 파일 수, 사람 정보 없음. 2026-12-09 A #138, 필드 추가). 파일이 없거나 `at`이 없거나 모양이 틀리면 `{"camera", "paused": true, "viewers"}`만 |
| `GET /api/smoke-live/events?camera=&limit=20` | `{"camera", "run_id", "events": [...]}` 그 카메라 **지금 run**(`status/latest.json`의 `run_id`)의 이벤트 파일만(`events/<run_id>_` 접두어, 최신순, 1~50). 상태 파일이 없거나 `run_id`가 없으면 `run_id: null`, 빈 목록. 사진이 있으면 API가 `snapshot_url`(10분 서명 URL)을 더하고, 같은 사진은 5분 동안 같은 URL을 준다(브라우저 캐시). 2026-12-09 A 리뷰로 "최근 run 우선"에서 바꿈 |
| `GET /api/smoke-live/series?camera=&minutes=5` | `{"camera", "run_id", "lines": [...]}` 그 카메라 지금 run의 최근 시계열 줄(1~30분). 그래프용이라 기본은 `boxes`·`polys`를 빼고, `shapes=true`면 넣는다(5분이면 좌표가 수 MB) |
| `POST /api/smoke-live/viewer` | 시청 신호, 본문에 `camera` ([streaming-control.md](streaming-control.md)) |
| `GET /api/smoke-live/playback-token?camera=` | 그 카메라 채널의 재생 주소 + 토큰 ([streaming-control.md](streaming-control.md)) |

`run.json`의 `source`는 그 작업자 설정의 카메라 이름이다. 카메라 ID와 같게 `frissewind-<camera>`로 적는다(예: `frissewind-kooks1`).
