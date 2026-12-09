---
description: "105 굴뚝 연기 실시간 탐지 시연 — 결과 릴레이 방식 작업 목록"
---

# Tasks: 굴뚝 연기 실시간 탐지 시연 — 결과 릴레이 방식

**Input**: `specs/b-collection/105-smoke-live-relay/` (spec.md, plan.md, research.md, data-model.md, contracts/, quickstart.md)

**Tests**: `pytest`를 쓴다(plan). **순수 함수**(기록 만들기·ID, 주소 만료·원본 시각 계산, 그리기 좌표, 송출 켜기·끄기 판단, ffmpeg 인자, 업로드 대기열)는 구현 전에 테스트를 먼저 쓰고 실패를 확인한 뒤 구현한다. 실제 YouTube·IVS·S3 연결은 [quickstart.md](quickstart.md)의 수동 검증으로 한다.

**Organization**: 사용자 스토리별 단계. US1(분석 영상 + 경보)과 US2(작업자 상태)는 둘 다 P1이다. US1이 영상·경보를, US2가 heartbeat·실행 구분·자동 실행을 맡는다. US3(녹화본 재생, P2)은 **후속으로 미뤘다**(spec Q11). API 라우트는 B가 `services/dashboard-api`에 만들고, 시연 화면은 A가 web-v3 CCTV 탭에 만든다(spec Q12). **최소 완료(MVP)는 Phase 1~4**: 회원이 시연 페이지에서 마스크가 그려진 라이브 영상과 경보 로그를 보는 것.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이고 선행 작업이 없어 병렬 가능
- **[Story]**: US1(영상 + 경보), US2(작업자 상태), US3(녹화본 재생)
- 🧑 **사람이 하는 작업**(실행, 확인, 팀 협의, 콘솔 작업, push). 에이전트는 실행하지 않는다.
- **[A]**: A의 작업(Terraform 새 스택 → 사람이 apply, web-v3 화면, API 리뷰). B는 요청·확인까지만 한다. (처음 계획의 [D] 작업은 spec Q12로 A에게 넘어갔다)
- **B 코드는 사용자가 직접 입력한다**: 에이전트는 채팅에 초안(테스트 먼저, 한국어 줄 주석)을 주고, 사용자가 입력·실행한다.

## 경로

- 코드 폴더: `smoke-video-analysis/` (이 문서의 상대 경로는 이 폴더 기준)
- 코드: `src/`(공용·순수 함수), `scripts/`(실행 스크립트), 테스트: `tests/`, 설정 예시: `config/`
- 커밋하지 않음: `config/live_worker.toml`, 대기열 `%LOCALAPPDATA%\smoke-live\spool\`, 영상·프레임·사진, AWS 키
- **Ultralytics를 import하는 스크립트**(`scripts/analyze_stream.py`, `scripts/run_live_worker.py`)는 spec 104 T008 팀 결정 전까지 커밋하지 않는다. `src/`의 순수 모듈과 테스트는 Ultralytics를 import하지 않게 만들어 커밋할 수 있게 한다.

---

## Phase 1: Setup · 준비와 협의

**Purpose**: 브랜치·도구·다른 담당 요청을 먼저 시작한다(A의 AWS 리소스가 US1 실연결의 선행).

- [x] T001 🧑 GitHub 이슈 "105 굴뚝 연기 실시간 탐지 시연(결과 릴레이)"를 만들고 Development → "Create a branch"로 브랜치를 만든다. spec 105 문서와 `.specify/feature.json` 변경을 그 브랜치에서 커밋한다.
- [x] T002 🧑 plan의 "A에 요청" 6개 항목을 A에게 이슈 또는 메시지로 전달한다(IVS BASIC·LOW·비공개 채널 서울, 버킷 `smokestack-vision-live-952900391026`의 `smoke-live/` + `snapshots/` 30일·`control/viewers/` 1일 수명 주기, 작업자 IAM 사용자 권한, API 역할 권한, SSM 자리 `/tms/smoke-live/ivs-stream-key`·`/tms/smoke-live/playback-private-key`, 비용 알림 IVS 추가·월 상한 $50).
- [x] T003 🧑 화면 담당 확인: A가 답변(2026-12-07). 화면은 web-v3 CCTV 탭(A), API는 B 작성·A 리뷰. 라우트 이름·폴링 주기 의견이 오면 contracts에 반영한다.
- [x] T004 [P] 🧑 (2026-12-07 완료, research R3에 버전·시간 동기화·절전 기록) 작업자 PC에 도구를 확인한다: `ffmpeg -version`(PATH), `.venv`에 `streamlink`·`boto3` 설치, Windows 시간 동기화 켜짐(spec Edge Cases), 절전 끄기(research R6). 버전을 research에 한 줄로 적는다.
- [x] T005 [P] `smoke-video-analysis/.gitignore`에 `config/live_worker.toml`을 추가한다(대기열은 저장소 밖 `%LOCALAPPDATA%`라 추가 불필요).
- [x] T006 [P] `config/live_worker.example.toml`을 만든다. 비밀값 없이 이름만: `worker`, `source.name`(`frissewind-kooks1`), `source.url`(YouTube 페이지 주소), `model.{name, weights, task, conf, imgsz}`, `rules.{fps, n_on, m_off, thr_on, max_gap}`, `video.{width, height, fps, bitrate_kbps}`, `upload.{enabled, bucket, prefix, aws_profile = "smoke-worker", heartbeat_seconds = 5, series_seconds = 1}`, `broadcast.{enabled, ingest_endpoint, stream_key_param}`, `control.{poll_seconds = 10, viewer_fresh_seconds = 90, linger_seconds = 180, max_broadcast_seconds = 14400}`, `spool.{dir, max_age_hours = 24}`. 값은 [contracts/streaming-control.md](contracts/streaming-control.md)와 plan D8의 기본값.

---

## Phase 2: Foundational · 모든 스토리의 기반

**Purpose**: spec 104에서 만든 실시간 초안을 프로젝트에 넣고, 계약 형식의 기록·설정·업로드를 만든다. US1·US2 모두 이것을 쓴다.

**⚠️ CRITICAL**: 이 단계가 끝나야 사용자 스토리 작업을 시작한다.

### 104 실시간 초안 반영 (채팅에서 받은 검증된 초안을 사용자가 입력)

- [x] T007 `tests/test_video_pipeline.py`에 `analyze_iter` 테스트 7개를 추가하고 실패를 확인한 뒤, `src/video_pipeline.py`에 `_parse`, `analyze_iter`(`("frame"|"confirmed"|"ended", n, item)`을 내보내는 생성기, `ended_by` = `"off"`/`"gap"`/`"stopped"`)를 넣고 `analyze`가 그것을 쓰게 바꾼다.
- [x] T008 [P] `tests/test_stream_source.py`(5개)를 먼저 쓰고 `src/stream_source.py`에 `LatestFrame`, `read_loop(open_cap, latest, stop, now, sleep, retry = 2.0, replay_fps = None)`, `sample_latest(latest, fps, now, sleep, stop, max_wait = 10.0)`(밀린 틱 몰아치기 방지 `next_tick = max(next_tick + period, now())`)를 만든다.
- [x] T009 [P] `tests/test_video_source.py`(3개)를 먼저 쓰고 `src/video_source.py`에 `is_url`, `source_name`(`unquote`), `source_label`(쿼리 제거)을 만든다.
- [x] T010 `scripts/analyze_video.py`를 `fill_defaults(a)`, `make_detector(a)`(반환 `{"boxes", "conf", "area", "polys"}`)로 나누고, `scripts/analyze_stream.py`(SIGINT → 멈춤 표시, 워밍업, JSONL start/frame/confirmed/ended)를 만든다. 🧑 합성 영상 반복 입력으로 실행해 경보가 뜨는지 본다. (Ultralytics import → 커밋 보류)

### 기록 형식 (계약 [contracts/live-records.md](contracts/live-records.md))

- [x] T011 [P] `tests/test_live_records.py`를 먼저 쓴다: `make_run_id("lab-pc", t)` = `"lab-pc-20261207T013353Z"`, `event_id(run_id, 3)` = `"<run_id>#3"`, `event_file(event_id)`가 `#`을 `_`로 바꿈, 시각 문자열이 "UTC ISO 8601 문자열, 밀리초, 끝에 `Z`", 반올림(면적 소수 둘째, 좌표 넷째, 신뢰도 셋째, 시간 길이 첫째), `run_record`·`event_confirmed`·`event_ended`(확정 필드 + 종료 필드, `ended_by`: `off` | `gap` | `stopped`)·`series_line`(연기 없으면 `"n": 0, "boxes": [], "polys": []`, `event_id`는 `null`)·`heartbeat`가 계약 예시와 같은 키를 갖는지, 모든 기록에 `schema_version: 1`.
- [x] T012 `src/live_records.py`를 구현해 T011을 통과시킨다. 다각형은 점 수를 줄여 "한 줄 4 KB 이하"를 지키는 `simplify_polys(polys, max_bytes = 4096)`를 포함한다(T011에 경계 테스트). 스트림 주소는 어떤 기록에도 넣지 않는다(data-model `source`).

### 설정과 업로드

- [x] T013 [P] `tests/test_live_config.py`를 먼저 쓰고 `src/live_config.py`에 `load_config(path)`(표준 `tomllib`, T006의 기본값 채움, 필수 값 없으면 무엇이 빠졌는지 알리는 오류)를 만든다. 업로드·송출을 켜면 버킷·수신 주소·SSM 이름이 필수, 예시 값(`<...>`)·모르는 이름(오타)·타입 오류도 모아 알린다. 이름에 `key`, `secret`, `token`, `password`가 들어간 항목과 키처럼 보이는 값(AWS 키 ID, `sk_` 송출 키, `/app/`이 붙은 수신 주소)은 거부한다. SSM 이름은 `..._param`(`/`로 시작)으로만 적는다(원칙 II).
- [x] T014 [P] `tests/test_uploader.py`를 먼저 쓴다(S3는 가짜 객체 주입): 올리기 성공 시 대기열에 안 남음, 실패 시 대기열에 S3 경로 그대로 저장, 재연결 시 오래된 것부터 올리고 지움, 같은 키를 두 번 올려도 한 파일(덮어쓰기), 24시간보다 오래된 `series/`만 버리고 `events/`·`snapshots/`는 남김, 분 단위 시계열 버퍼가 분이 바뀌면 새 파일로 넘어가고 한 파일 최대 120줄.
- [x] T015 `src/uploader.py`를 구현해 T014를 통과시킨다: `Uploader(put, spool_dir, now)`, `put_json(key, obj)`, `put_bytes(key, data, content_type)`, `flush_spool()`, `SeriesBuffer`(그 분의 줄을 모아 1초마다 분 파일 전체를 다시 올림). 실제 `put`은 `boto3` 세션(설정의 `aws_profile`)으로 만드는 얇은 함수 하나로 둔다. 로그에 본문·키를 남기지 않는다.

**Checkpoint**: `python -m pytest -q` 모두 통과. 기록이 계약 예시와 같은 모양으로 로컬 대기열에 쌓인다(업로드 끔).

---

## Phase 3: User Story 1 — 박스가 그려진 라이브 영상과 연기 경보 (Priority: P1) 🎯 MVP

**Goal**: 작업자가 YouTube 라이브를 받아 S07로 2fps 분석하고, 모든 프레임(30fps)에 최신 결과를 그린 분석 영상을 시청 중일 때만 IVS로 보내며, 경보·종료·시계열을 S3에 올린다. 회원은 시연 페이지에서 영상과 경보 로그·면적 그래프를 본다.

**Independent Test**: quickstart 시나리오 1(로컬만), 2(주소 갱신), 3(원본 시각), 4(S3·끊김 복구), 5(시청 시에만 송출).

### YouTube 수신과 원본 시각 (research R4·R5)

- [x] T016 [P] [US1] `tests/test_youtube_source.py`를 먼저 쓴다: 주소의 `/expire/<epoch>/`에서 만료 시각 읽기(없으면 `None`), "만료 30분 전" 재연결 시각 계산, 재생목록 문자열에서 첫 `#EXT-X-PROGRAM-DATE-TIME`·조각 번호·조각 길이 읽기(없으면 `None`), 프레임 시각 = 읽기 시작 조각(끝에서 3번째, research R5)의 원본 시각 + `CAP_PROP_POS_MSEC`, 여는 사이 재생목록이 바뀌면 다시 열기, 원본 시각이 없으면 받은 시각 − 평균 지연 + `time_source = "receive"`, 주소 얻기가 streamlink 실패 시 yt-dlp로 넘어감(둘 다 가짜 함수 주입), 로그용 주소 표시에서 쿼리·경로 키가 지워짐.
- [x] T017 [US1] `src/youtube_source.py`를 구현해 T016을 통과시킨다: `resolve_hls(page_url, runners)`(streamlink → yt-dlp, 720p 우선, 차단 우회 옵션 없음 FR-009), `parse_expire`, `refresh_at`, `first_pdt(playlist_text)`, `FrameClock`(연결마다 다시 맞춤). 🧑 실제 라이브로 만료 시각과 PDT를 출력해 본다(quickstart 2 1~2단계).
- [x] T018 [US1] `src/stream_source.py`의 `read_loop`에 (1) 모든 프레임을 넘기는 훅 `on_frame(frame, t_src)`, (2) `refresh_at`이 지나면 새 주소로 다시 여는 기능을 더한다. 주소 갱신 중에는 이벤트를 `gap`으로 끊지 않도록 `max_gap` 안에 다시 붙는지 `tests/test_stream_source.py`에 테스트를 먼저 추가한다. 새 연결이 다시 주는 지난 구간(원본 시각이 마지막보다 이르거나 같음)은 건너뛰고, `sample_latest`의 끊김 알림 시각도 원본 시각 기준으로 맞춘다. 연결 객체는 `youtube_source.LiveOpener`/`LiveConnection`(`stamp`, `refresh_t`, `time_source`).

### 그리기 (plan D9, FR-013)

- [x] T019 [P] [US1] `tests/test_overlay.py`를 먼저 쓴다(좌표 계산만): 0~1 박스·다각형 → 720p 픽셀 좌표, 상태 줄 글자(`● 실시간 분석 중`, `S07`, `분석 2fps`, 카메라 시각 KST, `지연 ~32s`, `박스는 0.5초마다 갱신`), 경보 중이면 빨간 테두리 표시값이 참, 결과가 2초보다 오래되면 마스크를 그리지 않음.
- [x] T020 [US1] `src/overlay.py`를 구현해 T019를 통과시킨다: `layout(result, status, size)`(순수) + `draw(frame, layout)`(OpenCV, 반투명 마스크·박스·상태 줄·빨간 테두리). 한글 글꼴이 필요하면 영문 표기로 바꾸고 spec에 메모한다.
- [x] T021 [US1] 경보 확정 순간 `draw` 결과를 720p JPEG(품질 80)로 만들어 `snapshots/<event_file>.jpg`로 올리는 함수를 `src/overlay.py`에 더하고, 이벤트 기록의 `snapshot` 경로와 맞는지 T019에 테스트를 추가한다.

### 시청 시에만 송출 ([contracts/streaming-control.md](contracts/streaming-control.md))

- [x] T022 [P] [US1] `tests/test_stream_control.py`를 먼저 쓴다(순수 함수 `decide(state, viewer_times, now, cfg)`): 송출 중 아님 + 90초 안 신호 → 켜기, 송출 중 + 마지막 신호 뒤 180초 → 끄기, 송출 중 + 4시간 초과 → 끄기 후 다음 확인에 신호 있으면 다시 켜기, 신호 확인 실패는 유지하되 `linger_seconds`보다 오래 실패하면 끄기, 신호 없음 → 계속 꺼짐.
- [x] T023 [US1] `src/stream_control.py`를 구현해 T022를 통과시키고, S3 `control/viewers/` 목록에서 각 파일의 `at`을 읽는 `read_viewers(list_keys, get_json)`를 더한다(가짜 함수로 테스트).
- [x] T024 [P] [US1] `tests/test_broadcaster.py`를 먼저 쓴다: `ffmpeg_args(cfg, ingest, key)`가 research R3 값(`libx264` Main, CBR `-b:v 2500k -minrate 2500k -maxrate 2500k -bufsize 5000k`, `-g` = fps × 2, `-pix_fmt yuv420p`, 무음 AAC 128k 48kHz `anullsrc`, `-f flv rtmps://<ingest>:443/app/<key>`)를 담음, 프레임 대기열이 차면 오래된 프레임을 버림(FR-015, 지연이 쌓이지 않음), 로그용 인자 문자열에서 송출 키가 가려짐.
- [x] T025 [US1] `src/broadcaster.py`를 구현해 T024를 통과시킨다: `Broadcaster.start()/stop()/push(frame)`, ffmpeg 표준입력에 원시 프레임 전달, ffmpeg가 죽으면 다음 `decide` 때 다시 시작, 송출 키는 SSM(`stream_key_param`)에서 시작할 때 읽고 메모리에만 둔다.

### 작업자 조립

- [x] T026 [US1] `scripts/run_live_worker.py`를 만든다(plan "작업자 구조"). 조립 부품은 `src/live_worker.py`(LiveSession·UploadPump·control_tick·local_put, 테스트 6개), 수신과 분석 사이에 `src/pacer.py`(5초 조각을 고르게 푸는 지연 버퍼, research R5 12-08, 테스트 5개): 설정 읽기 → 수신 스레드(T017·T018) → 분석 루프(`sample_latest` 2fps → `make_detector` S07 → `analyze_iter` → 기록 T012 → 업로더 T015) → 모든 프레임에 `overlay.draw` → 송출 중이면 `broadcaster.push` → 제어 스레드(10초, T023 → T025). 확정은 즉시 이벤트 파일 + 사진, 종료는 같은 파일 덮어쓰기, 시계열은 1초 묶음. `--no-upload`, `--no-broadcast`, `--show`(로컬 창), `--source <파일> --replay-fps 30`(가짜 입력). Ctrl+C와 작업 종료 신호에서 진행 중 이벤트를 `stopped`로 닫고 올린 뒤 끝낸다. (Ultralytics import → 커밋 보류)
- [ ] T027 [US1] 🧑 quickstart 시나리오 1(로컬만): 합성 영상 반복 입력, 업로드·송출 끔. 30fps 창에 마스크, 경보 콘솔 출력, 대기열 파일이 계약 필드와 같은지 확인.
- [ ] T028 [US1] 🧑 quickstart 시나리오 2·3: 실제 라이브 수신, 만료 5분 설정으로 주소 갱신, 카메라 시계와 `last_frame_at` 차이 2초 이내. (12-08 진행: 실제 라이브 수신·2fps 분석·버림 0 확인, heartbeat `lag_seconds` 9.5~10.4초. 주소 갱신·카메라 시계 비교는 남음)

### AWS 연결 (A 리소스 apply 후)

- [x] T029 [US1] [A] IVS 채널·버킷·IAM·SSM 자리·비용 알림 → `tms-smoke-live` 스택 apply 완료(2026-12-07, PR #121, spec 022). 수신 서버·채널 ARN·API 환경 변수(`SMOKE_LIVE_*`, 다음 API 배포부터)는 plan "A에 요청" 표.
- [x] T030 [US1] 🧑 (2026-12-07 완료, `tms-smoke-live-worker` 확인) A가 따로 전달한 작업자 접근 키를 작업자 PC에 프로필 `smoke-worker`로 등록하고(`aws configure --profile smoke-worker`, 리전 `ap-northeast-2`) `aws sts get-caller-identity --profile smoke-worker`로 `tms-smoke-live-worker`인지 확인한다. 키 값은 어디에도 출력·저장하지 않는다. (SSM 송출 키·재생 비밀키는 A가 등록 완료)
- [x] T031 [US1] 🧑 quickstart 시나리오 4: 업로드 켜고 실행, 경보 뒤 네트워크 1분 끊었다 복구. 빠진 줄 0, 같은 이벤트 파일 하나(SC-004). (12-08: `smoke-worker` 프로필로 `run.json`·`series/`·`status/latest.json` 업로드 확인. 12-09: 경보를 반복해 내려고 입력을 합성 영상 `synth_kooks1.mp4`로 바꿔 시험(실제 카메라 아님, `run.json`의 `source`는 설정값 그대로). run `lab-pc-20261209T012640Z`(끊김 없음): 시계열 493줄 = 분석 프레임 493장, 이벤트 39개 모두 하나씩·`ended`. run `lab-pc-20261209T013529Z`(비행기 모드 약 1분 24초, 10:36:33~10:37:57 KST): 그 사이 이벤트 12개(#8~#19)가 대기열에 쌓였다가 복구 직후 2초 안에 올라감, 분 파일 `0136`도 107줄로 복구 뒤 올라감, 시계열 621줄에 3초 넘는 빈 곳·중복 0, 이벤트 49개 모두 하나씩·`ended`(늦게 올라간 옛 상태가 종료 상태를 덮지 않음))
- [x] T032 [P] [US1] **API (B)** `services/dashboard-api/tests/test_smoke_live.py`를 먼저 쓰고(S3·SSM은 가짜 객체, 기존 `tests/test_dashboard.py`의 회원 토큰 방식을 따름) `services/dashboard-api/app/smoke_live.py`에 `APIRouter(prefix="/api/smoke-live")`, 모든 라우트에 `user: CurrentUser`를 만든다: `GET /events?limit=20`(최신순, 가장 최근 `run_id` 우선), `GET /series?minutes=5`(최근 분 파일들), `POST /viewer`(본문 `{"view_session_id": "<uuid>"}`, UUID가 아니면 400, `control/viewers/<id>.json`에 `{"view_session_id", "at": 서버 UTC}`), 설정은 환경 변수 `SMOKE_LIVE_BUCKET`·`SMOKE_LIVE_PREFIX`·`SMOKE_LIVE_CHANNEL_ARN`·`SMOKE_LIVE_PLAYBACK_URL`·`SMOKE_LIVE_PLAYBACK_KEY_PARAM`(없으면 503). `GET /playback-token`(SSM 비밀키로 ES384 JWT: `aws:channel-arn`, `aws:access-control-allow-origin` = `APP_ORIGIN`, `exp` 10분 → `{"url", "expires_at"}`, 토큰을 로그에 남기지 않음). 테스트는 비회원 403, 서명 검증(테스트용 키 쌍), 설정 없으면 503. `app/main.py`에는 `app.include_router(smoke_live.router)` 한 줄만 추가한다. 새 패키지 없음(`pyjwt[crypto]`, `boto3` 기존). Python 3.11 가상환경에서 `pytest`. 🧑 PR에서 A 리뷰(CODEOWNERS D·A).
- [ ] T033 [US1] [A] web-v3 CCTV 탭 시연 화면: IVS 웹 플레이어(토큰 붙인 주소), 아래 경보 로그(시각은 원본 시각을 KST로, 면적·덩어리 수·신뢰도, 종료면 지속 시간·최대 면적·끝난 이유)와 최근 5분 면적 그래프, 상태 2초·경보·시계열 5초 폴링, 페이지가 보이는 동안 30초마다 시청 신호(처음 열 때 즉시), "연구 시연 · 수증기에 반응할 수 있음"·사용 모델 표시(FR-011).
- [ ] T034 [US1] 🧑 quickstart 시나리오 5: 페이지를 열지 않고 10분 → IVS 오프라인, 열면 20초 안에 영상·지연 5초 이내, 닫으면 약 3분 뒤 송출 멈춤(SC-008·SC-009). 로그인하지 않은 브라우저에서 재생 주소만으로 재생되지 않는지 확인(FR-007). (12-08 사전 확인: 페이지 대신 시청 신호 파일을 직접 올려 약 6초 뒤 송출 시작, heartbeat `broadcasting: true`, IVS 스트림 세션 07:06:13~07:07:56 UTC 기록. SSM 송출 키 읽기 정상. 페이지 시험은 T033 뒤)

**Checkpoint**: 회원이 시연 페이지에서 마스크가 그려진 영상과 경보 로그·그래프를 본다(MVP).

---

## Phase 4: User Story 2 — 작업자 상태를 사이트에서 알기 (Priority: P1)

**Goal**: 사이트가 "실시간 분석 중 / 분석 일시 중지 / 영상 준비 중"을 구분하고, 다시 켠 작업자를 새 실행으로 구분한다. 작업자는 24시간 자동 실행된다.

**Independent Test**: quickstart 시나리오 6(상태 표시 시간), 7(2시간 무인 운영).

- [x] T035 [P] [US2] `tests/test_live_records.py`에 heartbeat 테스트를 더한다: `lag_seconds` = 작업자 시계 − `last_frame_at`, 진행 중 이벤트가 없으면 `"active": false`·`"event_id": null`, `broadcasting`과 `time_source`가 들어감, 업로드 키가 `smoke-live/status/latest.json` 하나.
- [x] T036 [US2] `scripts/run_live_worker.py`에 시작 때 `runs/<run_id>/run.json` 1회, 5초마다 `status/latest.json` 덮어쓰기를 더한다. 시작할 때마다 새 `run_id`.
- [x] T037 [US2] **API (B)** `services/dashboard-api/tests/test_smoke_live.py`에 테스트를 먼저 더하고 `app/smoke_live.py`에 `GET /api/smoke-live/status`: `status/latest.json` + 서버가 계산한 `paused`(지금 − `at` > 30초). 파일이 없으면 `paused: true`(작업자를 한 번도 켜지 않음).
- [ ] T038 [US2] [A] 시연 화면 상태 표시(contracts/streaming-control.md "페이지 표시 규칙"): 30초 넘게 heartbeat 없음 → "분석 일시 중지" + 마지막 분석 시각, `broadcasting` false → "영상 준비 중", true → 영상 재생. 지난 경보 기록은 일시 중지 중에도 보인다.
- [ ] T039 [US2] `scripts/install_live_worker_task.ps1`를 만든다: Windows 작업 스케줄러에 "로그온 시 실행", "실패하면 1분 뒤 다시 시작(무제한)", 작업 폴더·`.venv` 파이썬 경로 지정(research R6). 비밀값을 인자에 넣지 않는다. 지우는 명령도 함께 적는다.
- [ ] T040 [US2] 🧑 quickstart 시나리오 6: 작업자 끄면 30초 안에 "분석 일시 중지", 다시 켜면 10초 안에 "실시간 분석 중" + 새 `run_id`(SC-002).
- [ ] T041 [US2] 🧑 quickstart 시나리오 7: 작업 스케줄러로 2시간 무인 운영. 재시작 0회 또는 자동 재시작 후 정상, 경보 손실 0, CPU·메모리가 계속 늘지 않음(SC-003). 결과를 spec 105 `results/`(새 폴더)에 짧게 남긴다.

**Checkpoint**: 상태 표시만 보고 "지금 분석 중인지"를 답할 수 있다(SC-007 일부).

---

## Phase 5: User Story 3 — 작업자가 꺼져 있어도 녹화본으로 시연 (Priority: P2) ⏸ 후속

> **2026-12-07 이번 범위에서 뺌**(spec Clarifications Q11). 이 단계의 작업은 이번 PR에서 하지 않고 후속 작업을 위해 남겨 둔다. 발표 대비는 spec 104 `scripts/analyze_video.py`로 만든 오버레이 mp4를 직접 재생한다.
> **2026-12-09 다시 확인**: 시연은 작업자 라이브만으로 한다. 녹화본 재생 모드는 쓰지 않을 예정이다.

**Goal**: 미리 분석한 녹화본 영상(분석 영상 mp4)과 기록 묶음으로 같은 화면을 보여 준다.

**Independent Test**: 작업자를 끈 상태에서 재생 모드를 열어 영상 위치에 맞춰 로그·그래프가 나오는지 본다(SC-006).

- [ ] T042 [P] [US3] `tests/test_replay_set.py`를 먼저 쓴다: 녹화본 기록의 시각이 영상 시작 기준 초(`t`)로 바뀜, `manifest.json`에 영상 출처·라이선스·모델·규칙이 들어감, 라이선스 칸이 비면 만들기를 거부(FR-008).
- [ ] T043 [US3] `src/replay_set.py`와 `scripts/make_replay_set.py`를 만든다: 영상 파일 → (T026과 같은 분석·그리기) → 분석 영상 mp4(H.264) + `events.json` + `series.jsonl` + `manifest.json`. 입력은 FrisseWind 녹화본 또는 IJmond 합성 영상만(FR-008). (Ultralytics import → 스크립트 커밋 보류)
- [ ] T044 [US3] 🧑 녹화본 세트를 만들고, 연기 경보가 1번 이상 포함되는지 확인한다. 결과물은 저장소에 넣지 않고 A가 정한 위치(회원 전용, 예: 기록 버킷 `smoke-live/replay/`)에 올린다. 경로가 새로 생기므로 [contracts/s3-layout.md](contracts/s3-layout.md)에 `replay/`를 추가하고 A에 알린다.
- [ ] T045 [US3] [A] 시연 화면 재생 모드: 회원에게 짧은 서명 URL로 mp4 재생, 재생 위치에 맞춰 로그·그래프 표시, "녹화본 재생"을 영상 위에 계속 표시.
- [ ] T046 [US3] 🧑 작업자를 끈 상태에서 재생 모드 전체(영상 + 로그 + 그래프)를 확인한다(SC-006).

---

## Phase 6: Polish · 공통 마무리

- [x] T047 🧑 시연 전 선행: spec 104의 S07 heldout_v2 평가와 영상 확인을 끝낸다(spec Q10). 결과에 따라 설정 파일의 모델만 바꾼다. (heldout_v2·영상 확인은 2026-12-04 S07b에서 완료. 2026-12-09 남아 있던 운영 conf를 D05와 같은 규칙으로 kooks_1_val에서 다시 골라 **0.15 → 0.30**, spec 104 판단 메모 "S07 운영 conf 다시 고르기")
- [ ] T048 [P] ⏸ 후속(2026-12-09 이번 범위에서 뺌). 영상에 알아볼 수 있는 사람이 찍히는 경우를 위해, 실행 중 `control/pause_video` 표지를 두면 분석·기록은 계속하고 영상 송출만 멈추게 한다(spec Edge Cases). `tests/test_stream_control.py`에 테스트를 먼저 추가한다.
  - 뺀 이유: kooks_1은 원거리 굴뚝 화면이라 식별 가능한 인물이 찍히지 않고, 같은 화면이 이미 YouTube 공개 방송이다(우리 송출은 회원 전용 비공개 채널). 비상시에는 설정 `broadcast.enabled = false`로 다시 시작하면 분석·기록은 계속되고 영상만 꺼진다(이미 동작, T049 README에 적음).
  - 다시 살릴 때: 사람이 가까이 찍히는 카메라를 추가할 때. S3 표지는 작업자 IAM 권한(`control/viewers/*`만 읽기) 변경이 필요하므로 A와 정한다. 작업자 PC 로컬 파일 표지는 A 작업 없이 된다.
- [ ] T049 [P] `smoke-video-analysis/README.md`에 실시간 작업자 절(설정 복사, 로컬 시험, 작업 스케줄러 등록, 끄는 법)을 더한다. 끄는 법에 "영상만 끄기 = `broadcast.enabled = false`로 다시 시작(분석·기록은 계속)"을 포함한다. 비밀값·개인 경로를 쓰지 않는다.
- [ ] T050 🧑 저장소 점검(SC-005): `git status`에 `config/live_worker.toml`, 대기열, 영상·사진·키가 없다. `git diff --cached`에서 송출 키·토큰·스트림 주소가 없는지 확인한다.
- [ ] T051 🧑 비용 확인: 첫 주 IVS 송출 시간·시청 시간과 요금을 확인하고 plan의 비용 예와 비교한다(월 상한 $50, 카메라 3대로 $150).
- [ ] T052 🧑 FrisseWind.nu에 시연 결과를 공유한다(spec Assumptions "허가").
- [ ] T053 🧑 PR: spec·plan·tasks와 커밋 가능한 코드(`src/`, `tests/`, `config/live_worker.example.toml`, `scripts/install_live_worker_task.ps1`, `services/dashboard-api/app/smoke_live.py`·`main.py` 한 줄·`tests/test_smoke_live.py`)를 올리고 본문에 `Closes #<이슈번호>`. push는 사람이 한다.

---

## Phase 7: User Story 4 — 카메라 3대 (Priority: P1) 🎯 PR #116에 함께

> **2026-12-09 추가**(B 결정, spec Q13·FR-017·SC-010). 리뷰 중인 첫 PR(#116)에 함께 넣어, A가 화면(T033)을 처음부터 카메라 3대 기준으로 만든다. 계약은 이미 고쳤다(T054).

**Goal**: FrisseWind 카메라 3대를 한 작업자 PC에서 동시에 분석·기록하고, 회원이 고른 카메라 영상만 시청 시 송출한다.

**정한 것 (2026-12-09)**
- 카메라 ID: `kooks1`(Kooksfabriek 1, 지금 카메라), `kooks2`(Kooksfabriek 2), `hoogovens67`(Hoogovens 6&7).
- 경로: **모든 카메라를 `smoke-live/<camera>/...`로**(카메라 1대 경로도 옮김. 그 전 기록은 시험 기록이라 옮기지 않음). 그 아래 구조와 기록 형식(`schema_version` 1)은 그대로.
- 작업자: 카메라마다 설정 파일 하나로 따로 실행. 다른 값은 `source`, `upload.prefix`, `broadcast.stream_key_param`, `spool.dir`.
- API 설정: `SMOKE_LIVE_CHANNEL_ARN`·`SMOKE_LIVE_PLAYBACK_URL` 대신 `SMOKE_LIVE_CAMERAS`(JSON) 하나(plan "API" 3).
- PC 부하: 같은 카메라 3개 동시 분석·인코딩 통과(research R3, CPU 평균 41%).

**평가 누수 주의 (spec 104)**
- `kooks1`·`hoogovens67`은 spec 104 평가셋(kooks_1_val, heldout_v2 = kooks_1_test + hoogovens_6_7) 카메라다. 시연에서 얻은 프레임·경보를 학습에 쓰지 않는다.
- `kooks2`는 학습 카메라(ft_train/ft_val)라 모델이 이미 본 장면이다. 세 카메라의 경보 빈도·정확도를 비교할 때 이 차이를 적는다.

**아직 확인할 것**
- FrisseWind 허가가 세 카메라 모두에 해당하는지(지금 허가: 라이브 스트림 연구 사용 + 재배포·표시).
- IVS 월 상한: **$150으로 정함**(B 결정 2026-12-09, 월 100시간·평균 2명 기준 3대 동시 시청 약 $135). A가 T059에서 예산 값을 바꾼다.

**작업**
- [x] T054 B: spec.md(Q13, FR-007·FR-017, SC-010, 입력 가정), plan(규모, A 추가 요청 표, API 설정), 계약(`s3-layout.md` 카메라 ID·경로, `streaming-control.md` 카메라 목록·카메라별 시청 신호·재생 토큰, `live-records.md` API 표)을 고친다.
- [x] T055 B: `services/dashboard-api/tests/test_smoke_live.py`에 테스트를 먼저 더한다: 카메라 목록, 모든 라우트의 `camera` 필수·모르는 카메라 404 `unknown_camera`, 카메라별 경로(`smoke-live/<camera>/status/latest.json` 등), 시청 신호 경로, 재생 토큰의 채널 ARN이 그 카메라 것, 응답에 `camera`.
- [x] T056 B: `app/smoke_live.py`를 T055에 맞게 고친다(`SMOKE_LIVE_CAMERAS` 읽기, `GET /cameras`, `camera` 파라미터·본문). ruff·pytest 통과. (12-09: dashboard-api 119 passed, 2 skipped)
- [x] T057 B: 작업자 확인·수정: (1) `upload.prefix`가 기록·사진·시청 신호 경로에 모두 붙는지 테스트, (2) `spool.dir`이 비면 기본 폴더를 카메라마다 다르게(`%LOCALAPPDATA%\smoke-live\spool\<camera>`, 같은 폴더를 쓰면 다른 카메라 경로로 올라갈 수 있음). 테스트 먼저. (12-09: 업로드·시청 신호는 이미 접두어를 붙이고 있어 테스트만 추가. 설정은 `upload.prefix` 기본값을 비우고 업로드를 켜면 필수, `/`로 끝나는 모양 검사, 대기열 기본 폴더를 카메라마다. 작업자 테스트 273 passed)
- [ ] T058 B: 설정 예시를 카메라 3대 기준으로 고친다(`config/live_worker.example.toml`의 `prefix = "smoke-live/kooks1/"` 등, 다른 두 카메라는 바꿀 값만 주석으로). 실제 설정 3개는 커밋하지 않는다.
- [x] T059 [A] 인프라: 카메라 목록으로 IVS 채널 3개, 송출 키 SSM 자리 3개, 카메라별 수명 주기, 작업자·API 권한 `smoke-live/*/...`, API 설정 `smoke-live-cameras`, 예산 월 $150(plan "A에 요청" 추가 표). (12-09 A 적용, #136·PR #137: kooks1은 기존 채널, 송출 키 3개 SSM에 등록, 수신 주소는 세 카메라 같음, 옛 1대 경로·옛 키 이름은 거부)
- [ ] T060 [A] web-v3 CCTV 탭(T033)을 카메라 선택 기준으로: `GET /cameras`, 모든 호출에 `camera`, 카메라를 바꾸면 즉시 시청 신호.
- [ ] T061 🧑 B: 세 카메라 동시 라이브 시험(카메라마다 분석 1.8fps 이상·버림 0, 업로드 대역폭), 한 카메라만 볼 때 그 카메라만 송출되는지(SC-010, T034와 같은 방법).
- [ ] T062 B: PR #130 A 리뷰 반영(12-09). (1) 경보 사진 서명 URL을 사진마다 5분 재사용, (2) `/events`는 지금 run만(`events/<run_id>_`), (3) 망가진 상태 파일(`at`·`run_id` 없음)은 500이 아니라 일시 중지·빈 목록, (4) `smoke_live.py`·테스트를 `ruff format`으로 저장소 스타일에 맞춤, (5) 계약의 폴링 주기(상태 2초, 경보·시계열 5초)와 events 문구, (6) 설정 예시의 수신 주소 주석(세 카메라 같음), README 구조 줄. 테스트 먼저.

---

## Dependencies & Execution Order

### Phase 순서

- **Phase 1 (Setup)**: 바로 시작. T002(A 요청)는 일찍 보낼수록 좋다(T029의 선행).
- **Phase 2 (Foundational)**: Phase 1의 T005·T006 뒤. **모든 스토리를 막는다.**
- **Phase 3 (US1)**: Phase 2 뒤. 로컬 부분(T016~T028)은 A 리소스 없이 진행, AWS 연결(T031·T034)은 T029·T030 뒤.
- **Phase 4 (US2)**: Phase 2 뒤. T036은 T026(작업자 스크립트)에 덧붙이므로 T026 뒤.
- **Phase 5 (US3)**: ⏸ 후속(이번 범위 밖).
- **API(T032·T037)**: Phase 2의 계약 형식(T011·T012)만 있으면 작업자·AWS 없이 가짜 S3로 만들 수 있다. 실제 연결은 T029 뒤.
- **Phase 6 (Polish)**: T047은 실제 시연 전 언제든. T048은 ⏸ 후속(이번 범위 밖). 나머지는 원하는 스토리가 끝난 뒤.
- **Phase 7 (카메라 3대)**: PR #116에 함께. T055 → T056(API), T057 → T058(작업자)은 서로 독립. T059·T060(A)은 계약(T054)만 있으면 시작할 수 있다. T061은 T056~T060 뒤.

### 스토리 안의 순서

- 테스트 먼저 쓰고 실패 확인 → 구현 → 🧑 수동 확인
- `youtube_source`(T016·T017) → `stream_source` 확장(T018) → 작업자 조립(T026)
- `overlay`(T019~T021), `stream_control`(T022·T023), `broadcaster`(T024·T025)는 서로 독립 → 모두 T026 전에

### 다른 담당과의 의존

- A: T029 → T030·T031·T034, API(T032·T037)의 실연결
- A(화면): T033 → T034, T038 → T040. T033·T038은 B의 API(T032·T037) 응답 형식을 쓴다.
- A는 contracts만으로 가짜 응답을 두고 화면을 먼저 만들 수 있다(작업자·API 없이).

## Parallel Example

```text
# Phase 2: 서로 다른 파일
T008 stream_source  |  T009 video_source  |  T011 live_records 테스트  |  T013 live_config  |  T014 uploader 테스트

# Phase 3 (US1): 테스트 먼저, 서로 다른 모듈
T016 youtube_source 테스트  |  T019 overlay 테스트  |  T022 stream_control 테스트  |  T024 broadcaster 테스트

# 담당 간 병행
B: T016~T028 (로컬), T032·T037 (API, 가짜 S3)   A: T029 (Terraform), T033·T038 (web-v3 화면, 가짜 응답)
```

## Implementation Strategy

### MVP 먼저

1. Phase 1 → Phase 2 (테스트 통과, 로컬 대기열에 계약 형식 기록)
2. Phase 3 로컬(T016~T028): 업로드·송출 없이 화면 창에서 마스크 영상과 경보 확인
3. A 리소스 apply 뒤 T030~T034: 사이트에서 영상과 경보 확인 → **MVP 시연 가능**
4. Phase 4: 상태 표시와 자동 실행 → 장시간 운영
5. Phase 6: 점검·PR (Phase 5 녹화본 재생은 후속)

### 초안 진행 순서 (B 코드, 사용자가 입력)

`live_records` → `live_config` → `uploader` → `youtube_source` → `overlay` → `stream_control` → `broadcaster` → `run_live_worker` → API `smoke_live`(T032·T037) → `install_live_worker_task.ps1`. API는 `live_records` 뒤라면 언제든 끼워 넣을 수 있다(A의 apply를 기다리는 동안 하기 좋음). Phase 2의 104 초안(T007~T010)은 채팅에 이미 있으므로 먼저 입력한다.

## Notes

- 작업 수: 53개(Setup 6, Foundational 9, US1 19, US2 7, US3 5, Polish 7). 이번 범위는 US3를 뺀 **48개**.
- 담당(2026-12-07 Q11·Q12): API 라우트(T032·T037)는 B(A 리뷰), 시연 화면(T033·T038, web-v3 CCTV 탭)과 AWS(T029)는 A.
- 기록 형식을 바꾸면 [contracts/live-records.md](contracts/live-records.md)의 "바꾸는 규칙"을 따른다(필드 추가는 `schema_version` 유지, 뜻 변경은 올리고 A에 알림).
- 시연 결과(프레임·경보)를 spec 104 학습 데이터로 쓰지 않는다(kooks_1 평가셋 누수 방지). Phase 7에서 Hoogovens 6&7을 더하면 이 카메라도 같다(heldout_v2).
