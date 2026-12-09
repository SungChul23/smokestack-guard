# Data Model: 굴뚝 연기 실시간 탐지 시연

spec의 Key Entities를 구현에 쓸 필드로 옮긴 것이다. JSON 형식과 단위는 [contracts/live-records.md](contracts/live-records.md)가 정본이다.

## 공통 규칙

- 시각은 모두 UTC ISO 8601, 밀리초까지(`2026-12-07T01:33:53.277Z`). 화면에서만 한국 시각으로 바꾼다.
- 시각의 기준은 원본 stream 시각(`time_source = "stream"`). 원본 시각을 얻지 못하면 받은 시각 근사(`"receive"`).
- 면적은 화면 대비 %(0~100), 좌표는 화면 비율(0~1, 왼쪽 위가 0).
- 모든 기록에 `schema_version`(처음 `1`)과 `run_id`를 넣는다.

## 실행 (run)

| 필드 | 설명 |
|---|---|
| run_id | `<작업자 이름>-<시작 UTC, YYYYMMDDTHHMMSSZ>` 예: `lab-pc-20261207T013353Z` |
| started_at | 작업자 시작 시각 |
| worker | 작업자 이름(설정 파일) |
| source | 카메라 이름(예: `frissewind-kooks1`). 스트림 주소는 남기지 않음(일시 키 포함) |
| model | `{name: "S07", weights: "ijmond_seg_s07_neg300/best.pt", task: "seg", conf: 0.15, imgsz: 640}` |
| rules | `{fps: 2, n_on: 3, m_off: 4, thr_on: 0.01, max_gap: 10}` |
| video | `{width: 1280, height: 720, fps: 30, bitrate_kbps: 2500}` |

## 살아 있음 신호 (heartbeat) — 5초마다, `status/latest.json` 덮어쓰기

| 필드 | 설명 |
|---|---|
| run_id, at | 실행, 이 신호를 만든 시각(작업자 시계) |
| last_frame_at | 마지막으로 분석한 프레임의 원본 시각 |
| lag_seconds | 현장 대비 지연 = 작업자 시계 − last_frame_at |
| area, active, event_id | 현재 면적, 이벤트 진행 중 여부, 진행 중 이벤트 |
| broadcasting | 영상 송출 중 여부 |
| time_source | `stream` / `receive` |

사이트 판단: `at`이 30초보다 오래되면 "분석 일시 중지".

## 경보 이벤트 (event)

`events/<event_id>.json` 한 파일을 상태가 바뀔 때 덮어쓴다(확정 → 종료).

| 필드 | 설명 |
|---|---|
| event_id | `<run_id>#<번호>` (파일 이름에서는 `#` 대신 `_`) |
| state | `confirmed` → `ended` |
| start_at, confirmed_at, end_at | 시작(연속 구간의 첫 프레임), 확정, 끝(종료 때만) |
| duration_s, max_area, mean_area, area_integral, peak_at, growth_rate | 종료 때 채움(spec 104 Event와 같은 계산) |
| area_at_confirm, n_masks_at_confirm, conf_max_at_confirm | 확정 순간 값 |
| ended_by | `off`(사라짐) / `gap`(끊김) / `stopped`(작업자 중지) |
| snapshot | 경보 사진 경로(`snapshots/<event_id>.jpg`) 또는 없음 |
| model, rules | run과 같은 값(이벤트만 따로 읽어도 출처를 알 수 있게) |

상태 변화: (없음) → `confirmed`(확정 순간 즉시 업로드) → `ended`(끝난 순간 즉시 업로드). 같은 파일을 덮어쓰므로 재전송해도 중복이 생기지 않는다.

## 면적 시계열 (series) — 1초 묶음, 분 단위 파일

`runs/<run_id>/series/<YYYYMMDDTHHMM>.jsonl`, 한 줄에 분석 프레임 하나.

| 필드 | 설명 |
|---|---|
| at | 원본 시각 |
| area, n, conf_max, active, event_id | 면적, 덩어리 수, 최고 신뢰도, 진행 중 여부, 이벤트 |
| boxes | `[[cx, cy, w, h], ...]` (0~1) |
| polys | Segmentation 마스크 외곽선 `[[[x, y], ...], ...]` (0~1, 점 수를 줄여 한 줄 4 KB 이하) |

작업자는 1초마다 그 분 파일에 줄을 덧붙여 **분 파일 전체를 다시 올린다**(S3는 덧붙이기가 없음). 한 파일은 최대 120줄.

## 시청 신호 (viewer) — 사이트가 씀

`control/viewers/<view_session_id>.json`

| 필드 | 설명 |
|---|---|
| view_session_id | 페이지를 열 때 만든 무작위 ID(사용자 이름·이메일 넣지 않음) |
| at | 마지막 신호 시각(API 서버 시계) |

## 경보 장면 사진 (snapshot)

`snapshots/<event_id>.jpg`: 확정 순간 프레임에 마스크·박스·시각을 그린 720p JPEG(품질 80, 약 100 KB). 30일 뒤 수명 주기로 삭제.

## 작업자 로컬 대기열

`%LOCALAPPDATA%\smoke-live\spool\`에 올리지 못한 파일을 S3 경로 그대로 저장한다. 다시 연결되면 오래된 것부터 올리고 지운다. 24시간보다 오래된 시계열은 버리고(경보·종료·사진은 버리지 않음) 로그에 남긴다.
