# Implementation Plan: 굴뚝 연기 실시간 탐지 시연 — 결과 릴레이 방식

**Branch**: `105-smoke-live-relay` (이슈에서 사람이 만든다) | **Date**: 2026-12-07 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/b-collection/105-smoke-live-relay/spec.md`

## Summary

FrisseWind.nu의 YouTube 라이브(Kooks Fabriek 1)를 **로컬 작업자 PC**가 받아 spec 104의 Segmentation 모델 S07로 0.5초마다 분석하고, 받은 모든 프레임에 최신 결과(마스크·박스·상태)를 그린 **분석 영상**을 회원이 보고 있을 때만 **Amazon IVS(BASIC, 비공개 채널)**로 송출한다. 경보·종료·면적 시계열·살아 있음 신호는 **S3**에 기록하고, dashboard-api(B가 라우트 추가)가 회원에게 읽어 주며, web-v3 CCTV 탭(A)이 영상 아래 로그와 그래프로 보여 준다.

AWS는 YouTube에 접속하지 않는다(클라우드 IP 차단 확인, spec Q1·Q7). 작업은 세 담당으로 나뉜다.

| 담당 | 맡는 것 | 이 plan의 산출물 |
|---|---|---|
| **B** | 작업자(수신, 분석, 그리기, 송출, 기록 업로드), 기록 계약, **API 라우트**(상태·경보·시계열·시청 신호·재생 토큰) | 코드: `smoke-video-analysis/`, `services/dashboard-api/app/smoke_live.py` · 계약: [contracts/](contracts/) |
| **A** | IVS 채널, S3 경로·수명 주기, 작업자·API 권한, SSM 비밀값 자리, 서버 환경 변수, 비용 알림, **시연 화면(web-v3 CCTV 탭)**, API 리뷰 | 아래 "A에 요청" — 인프라는 `tms-smoke-live` 스택으로 apply 완료(PR #121) |

API는 기록 계약을 정한 B가 만들고 A가 리뷰한다(2026-12-07 결정, A 답변). 화면은 이제 web-v3이고 프론트는 A가 맡는다. `services/dashboard-api/`는 D·A가 CODEOWNERS이므로 PR에서 승인을 받는다. 기존 파일은 `app/main.py`에 라우터 등록 한 줄만 바꾼다.

## Technical Context

**Language/Version**: Python 3.12(`smoke-video-analysis/.venv`, 2026-12-07 확인).

**Primary Dependencies**: 작업자 — `ultralytics`(S07 추론, spec 104 T008 라이선스 확인 대상), `opencv-python`, `numpy`, `streamlink`(YouTube 주소 얻기, 실패 시 `yt-dlp`), **ffmpeg**(영상 인코딩·RTMPS 송출, 별도 실행 파일), `boto3`(S3 업로드·SSM 읽기). API(B) — 기존 `services/dashboard-api`(FastAPI, Python 3.11). JWT(ES384) 서명은 이미 의존성에 있는 `pyjwt[crypto]`, S3·SSM은 이미 있는 `boto3`를 써서 **새 패키지를 추가하지 않는다**. 회원 확인은 기존 `app/auth.py`의 `CurrentUser`.

**Storage**: S3 하나(기록·경보 사진·시청 신호). DB 없음([research R8](research.md)). 경로: [contracts/s3-layout.md](contracts/s3-layout.md). 작업자 로컬에는 업로드 대기분만 최대 24시간.

**Testing**: `pytest`. 순수 함수(기록 만들기·ID, 시각 계산, 송출 켜기·끄기 판단, 업로드 대기열, 그리기 좌표, 주소 만료 계산)는 테스트를 먼저 쓴다. 실제 YouTube·IVS·S3 연결은 [quickstart.md](quickstart.md)의 수동 검증으로 한다.

**Target Platform**: 작업자 = Windows 11 PC(GPU 불필요, CPU에서 S07 60 ms/프레임). API = 기존 dashboard-api(EC2 ASG). 화면 = web-v3 CCTV 탭(A). 영상 = IVS 서울 리전.

**Project Type**: 장시간 실행 작업자(로컬 데몬) + 기존 웹 서비스에 라우트·페이지 추가.

**Performance Goals**: 분석 2fps(프레임당 60 ms로 여유 8배), 영상 720p 30fps 송출, 경보 확정 → 사이트 5초 이내, 영상 지연(작업자 수신 → 시청자) 5초 이내, 페이지 열고 20초 안에 영상 시작, 24시간 무인 운영.

**Constraints**: 회원 전용(영상 포함), YouTube 차단 우회 금지, 영상·프레임·키를 저장소에 넣지 않음, 원본 TMS 버킷과 분리, 송출 대역폭 약 2.6 Mbps(영상 2.5 + 무음 오디오 0.13), 비용 월 상한(A와 정함, 제안 $50).

**Scale/Scope**: 카메라 3대(2026-12-09, 처음 계획은 1대), 작업자 PC 1대에서 카메라마다 작업자 하나씩, 시청자 회원 수 명, 경보 하루 수십 건 이하, 시계열 기록 하루 약 86,400점(2fps × 하루 / 묶음 1초 → 파일은 분당 1개).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 판정 | 근거 |
|---|---|---|
| I. 수집 연속성 | ✅ | TMS 수집 Lambda·스케줄·원본 버킷을 건드리지 않는다. 기록은 새 S3 위치에만 쓴다. |
| II. 비밀값 비공개 | ✅ | IVS 송출 키와 재생 토큰 서명 비밀키는 SSM SecureString에 **사람이** 넣고, 코드는 이름만 쓴다. 작업자의 AWS 키는 작업자 PC의 AWS 프로필에만 둔다. 기록·로그에 키·토큰을 쓰지 않는다(스트림 주소의 일시 키 포함). (FR-010) |
| III. 코드로 만들고 적용은 사람이 | ✅ | IVS 채널, S3, IAM, SSM 자리는 A가 Terraform으로 만들고 사람이 apply한다. 이 plan은 리소스를 만들지 않는다. 부여 권한은 아래 "권한·비용 영향"에 적는다. |
| IV. 데이터 계약 우선 | ✅ | 기록 형식·경로·송출 제어를 [contracts/](contracts/)에 먼저 정하고, API(B)와 화면(A)은 그 계약으로 읽는다. TMS 계약(C 영역)과 연결되지 않는다. |
| V. 같은 조건의 정직한 비교 | ✅ | 모델을 바꿔도 모든 기록에 모델 이름·버전·conf·규칙이 남아(FR-005) 기간별로 구분해 비교할 수 있다. 시연 결과를 spec 104 학습 데이터로 쓰지 않는다(평가 누수 방지). |
| VI. 설명 가능한 결과 | ✅ | 경보마다 모델, conf, 확정 규칙, 원본 시각, 시각의 출처(`time_source`)를 남기고, 화면에 모델과 한계를 표시한다(FR-011). |

### 권한·비용 영향

**부여할 권한**(최소 범위, A가 Terraform으로)

| 주체 | 권한 | 이유 |
|---|---|---|
| 작업자 전용 IAM 사용자 | 기록 버킷 `smoke-live/runs/*`, `smoke-live/status/*`, `smoke-live/snapshots/*`에 `s3:PutObject` | 기록·사진 올리기 |
| 〃 | `smoke-live/control/viewers/*`에 `s3:ListBucket`(접두어 조건), `s3:GetObject` | 시청 신호 확인 |
| 〃 | SSM 파라미터 1개(IVS 송출 키) `ssm:GetParameter` + `alias/aws/ssm` 복호화 | 송출 키 읽기 |
| dashboard-api 서버 역할 | 기록 버킷 `smoke-live/*` 읽기(`GetObject`, 접두어 `ListBucket`) | 상태·경보·시계열 읽기 |
| 〃 | `smoke-live/control/viewers/*`에 `s3:PutObject` | 시청 신호 쓰기 |
| 〃 | SSM 파라미터 1개(재생 토큰 서명 비밀키) `ssm:GetParameter` + 복호화 | 재생 토큰 서명 |

작업자 IAM 사용자는 `s3:DeleteObject`, 다른 버킷, IVS 관리 권한을 갖지 않는다. 접근 키는 사람이 만들어 작업자 PC에만 넣고 90일마다 바꾼다.

**예상 비용**([research R1](research.md)): 입력 $0.20/송출 시간(BASIC) + 출력 $0.125/시청 시간(한국 HD). 월 100시간 송출·평균 2명 시청이면 약 $45, 리허설 수준(월 10시간·3명)이면 약 $6. S3는 하루 수 MB와 초당 몇 건 요청이라 월 $1~2. 첫 12개월은 BASIC 입력 월 5시간·SD 출력 월 100시간 무료. **월 상한 제안 $50**, 넘을 때 기존 비용 알림으로 메일. **2026-12-09 카메라 3대로 $150으로 올림**(채널마다 송출 시간이 따로 붙어 3대를 동시에 보면 약 3배, 아래 "A에 요청" 추가 표).

**외부 패키지·프로그램**: `streamlink`(YouTube 라이브 주소 얻기, 연구 허가 범위의 공개 라이브만), `ffmpeg`(H.264 인코딩·RTMPS 송출, 파이썬 바깥 실행 파일), `boto3`(S3·SSM). `ultralytics`는 spec 104와 같이 T008 결정 전까지 관련 스크립트를 커밋하지 않는다.

## 설계 결정 (Phase 0 결과, 근거는 [research.md](research.md))

| # | 결정 | 근거 |
|---|---|---|
| D1 | 영상은 **IVS BASIC 비공개 채널**, 서울 리전 | R1, R2 |
| D2 | 송출은 ffmpeg RTMPS, 720p 원본 fps, CBR 2.5 Mbps, 키프레임 2초, 무음 AAC | R3 |
| D3 | YouTube 주소는 만료 30분 전 재발급, 끊기면 즉시 재발급 | R4 |
| D4 | 프레임 시각 = 첫 조각 원본 시각 + 재생 위치, 실패 시 받은 시각 근사(`time_source` 표시) | R5 |
| D5 | 24시간 운영은 작업 스케줄러(로그온 시 실행, 실패 시 1분 뒤 재시작) | R6 |
| D6 | 시청 시에만 송출: 신호 30초, 확인 10초, 켜기 조건 90초 안 신호, 끄기 3분, 최대 4시간 | R7 |
| D7 | 기록은 S3만, 상태 1개 덮어쓰기 + 이벤트 ID 파일 + 분 단위 시계열 | R8 |
| D8 | 모델 S07, conf 0.15, 2fps, N=3, M=4. 모델 경로·이름은 설정 파일로 받는다 | spec Q10 |
| D9 | 영상 위 표시: 마스크(반투명)·박스, 상태 점, 모델, "분석 2fps", 카메라 시각, 현장 대비 지연, 경보 중이면 빨간 테두리. OpenCV 기본 글꼴은 한글을 못 그려 상태 줄은 영문(`LIVE | S07 | analysis 2fps | <KST 시각> | delay ~32s | boxes update every 0.5s`), 결과가 2초보다 오래되면 마스크를 그리지 않음 | spec FR-013 |

## 작업자 구조

```
[수신 스레드]  youtube_source: 주소 얻기·만료 전 재발급·원본 시각
               stream_source.read_loop: 모든 프레임을 받아 최신 1장 보관 (+ 송출용 전달)
[분석 루프]    sample_latest(2fps) → S07 → analyze_iter → 기록(live_records) → uploader
[그리기·송출]  모든 프레임(30fps)에 최신 결과를 overlay로 그림
               → broadcaster: 시청 중이면 ffmpeg 표준입력으로 넘겨 IVS로 송출, 아니면 버림
[업로드 스레드] uploader: 경보·종료 즉시, 시계열 1초 묶음, 살아 있음 5초. 실패 시 로컬 대기
[제어 스레드]  10초마다 시청 신호 확인 → broadcaster 켜기·끄기
```

## Project Structure

### Documentation (this feature)

```text
specs/b-collection/105-smoke-live-relay/
├── spec.md
├── plan.md              # 이 파일
├── research.md          # Phase 0
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1
├── contracts/
│   ├── live-records.md       # 기록 형식 (API·화면이 읽음)
│   ├── s3-layout.md          # 경로·권한·보관 (A·D)
│   └── streaming-control.md  # 시청 신호와 송출 켜기·끄기 (B·D)
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks에서 만듦
```

### Source Code (repository root)

```text
smoke-video-analysis/
├── src/
│   ├── video_pipeline.py     # (104 초안 반영) analyze_iter, 확정·종료 기록
│   ├── stream_source.py      # (초안 있음) 최신 프레임, 재연결 + 프레임 전달 훅 추가
│   ├── video_source.py       # (초안 있음) 링크 판별·이름
│   ├── youtube_source.py     # 새로: 주소 얻기(streamlink→yt-dlp), 만료 계산, 원본 시각
│   ├── overlay.py            # 새로: 마스크·박스·상태 그리기 (좌표 계산은 순수 함수)
│   ├── live_records.py       # 새로: 계약 형식의 기록 만들기, run_id·event_id
│   ├── stream_control.py     # 새로: 시청 신호 → 송출 켜기·끄기 판단 (순수 함수)
│   ├── broadcaster.py        # 새로: ffmpeg 프로세스 시작·종료, 프레임 넘기기
│   ├── uploader.py           # 새로: S3 업로드, 로컬 대기열, 재전송
│   ├── live_config.py        # 새로: 설정 파일 읽기(tomllib)·기본값·비밀값 거부 (tasks에서 추가)
│   └── replay_set.py         # 후속(US3): 녹화본 시연 세트 기록 변환
├── scripts/
│   ├── analyze_stream.py     # (초안 있음) 로컬 시험용
│   ├── run_live_worker.py    # 새로: 전체 작업자 (설정 파일 읽기, 스레드 시작, 종료 처리)
│   ├── install_live_worker_task.ps1  # 새로: 작업 스케줄러 등록 (research R6)
│   └── make_replay_set.py    # 후속(US3): 녹화본 분석 영상 + 기록 만들기
├── config/
│   └── live_worker.example.toml  # 설정 예시 (비밀값 없음, 실제 파일은 .gitignore)
└── tests/
    ├── test_stream_source.py, test_video_source.py  # 104 초안
    ├── test_youtube_source.py
    ├── test_overlay.py
    ├── test_live_records.py
    ├── test_live_config.py
    ├── test_stream_control.py
    ├── test_broadcaster.py
    ├── test_uploader.py
    └── test_replay_set.py        # 후속(US3)

services/dashboard-api/
├── app/
│   ├── smoke_live.py         # 새로: APIRouter(prefix="/api/smoke-live"), 라우트 5개, S3·SSM 읽기, JWT 서명
│   └── main.py               # 라우터 등록 한 줄만 추가
└── tests/
    └── test_smoke_live.py    # S3·SSM은 가짜 객체로
```

**Structure Decision**: 작업자는 spec 104와 같은 `smoke-video-analysis/` 폴더를 쓴다(모델·시간 처리를 그대로 재사용). API는 기존 `services/dashboard-api/`에 새 파일 하나로 붙여 D의 기존 라우트와 충돌을 줄인다. 화면은 web-v3 저장소의 CCTV 탭(A)에 추가한다.

## A에 요청 (Terraform, 별도 plan·사람이 apply)

**완료(2026-12-07)**: A가 독립 스택 `tms-smoke-live`(spec `specs/a-platform/022-smoke-live-infra/`, PR #121)로 1~6을 만들고 apply까지 마쳤다. 연결 약속은 022의 `contracts/smoke-live-infra-interface.md`가 정본이다. 아래는 요청 당시 목록과 실제 결과다.

| 항목 | 실제 값 |
|---|---|
| 채널 | `tms-smoke-live`, BASIC·LOW·비공개, ARN `arn:aws:ivs:ap-northeast-2:952900391026:channel/ndr2ej0xUyrG` |
| 버킷 | `smokestack-vision-live-952900391026`, 접두어 `smoke-live/`, `snapshots/` 30일·`control/viewers/` 1일 |
| 작업자 사용자 | `tms-smoke-live-worker`, 작업자 PC 프로필 **`smoke-worker`**. `status/`·`runs/`·`events/`·`snapshots/` 쓰기(지우기 없음), `control/viewers/` 목록·읽기, 송출 키 SSM 읽기 |
| API 권한 | 서버 역할에 별도 정책 `tms-smoke-live-api` |
| 송출 키 | Terraform이 값을 읽지 않아 **상태 파일에 남지 않는다.** SSM `/tms/smoke-live/ivs-stream-key` |
| 재생 키 | 비밀키 SSM `/tms/smoke-live/playback-private-key` |

1. IVS 저지연 채널 1개: 종류 BASIC, 지연 LOW, **비공개 재생**(재생 키 쌍 등록), 서울 리전. 녹화 설정 없음(FR-014).
2. 기록 저장 위치: 새 버킷 `smokestack-vision-live-952900391026`(제안, 원본 TMS 버킷과 분리)의 `smoke-live/`. `snapshots/`는 **30일**, `control/viewers/`는 **1일** 수명 주기. 나머지는 보관(작은 기록).
3. 작업자 전용 IAM 사용자 1명과 위 "부여할 권한". 접근 키 발급은 사람이 한다.
4. dashboard-api 서버 역할에 위 권한 추가, 서버 환경 변수 추가(아래 API 3).
5. SSM SecureString 자리 2개: `/tms/smoke-live/ivs-stream-key`, `/tms/smoke-live/playback-private-key`. 값은 Terraform 밖에서 넣는다(상태 파일에 남지 않음, A 확인).
6. 비용 알림에 IVS 추가, 월 상한 $50 제안.
**추가 요청 (2026-12-09, 카메라 3대 — tasks Phase 7)**: 카메라 목록 `kooks1`·`kooks2`·`hoogovens67`([contracts/s3-layout.md](contracts/s3-layout.md))을 하나 두고 그 목록으로 만든다.

| 항목 | 바꿀 것 |
|---|---|
| 채널 | 카메라마다 1개(지금 `tms-smoke-live` 채널은 `kooks1`로 써도 됨). 재생 키 쌍은 그대로 하나 |
| 송출 키 | SSM 자리 카메라마다 `/tms/smoke-live/ivs-stream-key/<camera>`(값은 사람이 넣음) |
| 수명 주기 | 카메라마다 `smoke-live/<camera>/snapshots/` 30일, `smoke-live/<camera>/control/viewers/` 1일(수명 주기는 와일드카드가 안 됨) |
| 작업자 권한 | 경로를 `smoke-live/*/status/*` 등으로(`*` = 카메라), 시청 신호 목록 조건 `smoke-live/*/control/viewers/*`, 송출 키 `/tms/smoke-live/ivs-stream-key/*` |
| API 권한 | 같은 방식으로 `smoke-live/*/...` |
| API 설정 | `smoke-live-channel-arn`·`smoke-live-playback-url` 대신 `smoke-live-cameras`(JSON, 아래 API 3) |
| 예산 | **월 상한 $50 → $150**(B 결정 2026-12-09, `ivs_budget_usd`). 월 100시간·평균 2명 기준 카메라 선택(한 번에 1대 송출) 약 $45, 3분할(3대 동시) 약 $135. 예산은 알림만 하고 송출을 막지 않는다 |
| 화면 | 카메라 선택(또는 3분할), 시청 신호·재생 토큰에 `camera` |

7. **시연 화면**: web-v3(`smokestack-guard-web-v3`) **CCTV 탭**에 붙인다(프론트는 A 담당, 2026-12-07 A 답변). 내용: IVS 웹 플레이어(영상) + 아래 경보 로그·면적 그래프, 상태 표시(실시간 분석 중 / 분석 일시 중지 / 영상 준비 중), "연구 시연 · 수증기에 반응할 수 있음"·사용 모델 표시, 상태 2초·경보·시계열 5초 폴링(12-09 A 결정, contracts/streaming-control.md), 페이지가 보이는 동안 30초마다 시청 신호.
8. `services/dashboard-api` PR 리뷰(`smoke_live.py`).

## API (B가 `services/dashboard-api`에 구현)

1. 라우트(모두 회원 전용 `CurrentUser`): 상태, 최근 경보, 최근 시계열, 시청 신호, 재생 토큰. 형식은 [contracts/live-records.md](contracts/live-records.md)와 [contracts/streaming-control.md](contracts/streaming-control.md).
2. 재생 토큰: SSM의 비밀키로 ES384 JWT 서명(이미 있는 `pyjwt[crypto]`, 새 패키지 없음), 만료 10분, 허용 출처 = 사이트 도메인(기존 `APP_ORIGIN` 환경 변수).
3. 환경 변수(서버 설정, 비밀값 아님, A가 SSM `/tms/app/config/smoke-live-*`에 두어 배포 때 서버가 받음): `SMOKE_LIVE_BUCKET`, `SMOKE_LIVE_PREFIX`, `SMOKE_LIVE_CHANNEL_ARN`, `SMOKE_LIVE_PLAYBACK_URL`(재생 주소 `…m3u8`, 뒤에 `?token=`), `SMOKE_LIVE_PLAYBACK_KEY_PARAM`(재생 비밀키의 SSM **이름**). 값이 없으면(로컬 PC 등) 해당 라우트는 503으로 답한다.
   - **2026-12-09 카메라 3대로 바꿈**: `SMOKE_LIVE_CHANNEL_ARN`·`SMOKE_LIVE_PLAYBACK_URL` 대신 `SMOKE_LIVE_CAMERAS` 하나(JSON 문자열, 카메라 ID → `{"name", "channel_arn", "playback_url"}`, 순서 = 화면 순서). 나머지 3개는 그대로. 각 카메라 기록은 `SMOKE_LIVE_PREFIX` + `<camera>/` 아래([contracts/s3-layout.md](contracts/s3-layout.md)).
4. 재생기: 화면은 IVS 공식 웹 플레이어(amazon-ivs-player)를 쓴다(022 research R9). 일반 HLS 재생기보다 지연이 짧아(약 2~5초 대 6~15초) 경보 로그와 영상의 어긋남이 줄어든다. API의 재생 토큰 형식은 재생기와 무관하다.

## D

이 spec에서 D가 맡는 작업은 없다. `services/dashboard-api`는 CODEOWNERS에 D도 있어 PR 알림이 간다.

## 범위 밖 (후속)

- **녹화본 재생 모드(US3, SC-006)**: 2026-12-07 이번 범위에서 뺌. 작업자가 꺼졌을 때는 마지막 분석 시각과 지난 경보만 보여 준다. 발표 대비는 spec 104 `analyze_video.py`로 만든 오버레이 mp4를 직접 재생한다.
- 작업자를 클라우드로 옮기기(FrisseWind RTMP 추가 송출 승인 후)
- 외부 공개(spec Q8의 네 조건)
- 영상 녹화 보관, 지난 경보 검색용 RDS 복사본
- Segmentation보다 나은 모델로 교체(설정 변경으로 가능하게만 해 둠)
- **영상과 로그를 장면 단위로 맞추기**: 작업자가 송출 중 IVS timed metadata(`PutMetadata`, 1 KB 이하, 채널당 초당 5회)로 `{"at": 원본 시각, "event_id"}`를 넣으면, amazon-ivs-player가 그 장면이 보이는 순간 `TEXT_METADATA_CUE`로 알려 준다. 작업자 사용자에 채널 하나에 대한 `ivs:PutMetadata` 권한이 필요하다(A). MVP에서는 원본 시각을 기록과 영상에 함께 남기는 것으로 비교한다.

## Complexity Tracking

| 추가하는 것 | 이유 | 더 단순한 방법을 쓰지 않은 이유 |
|---|---|---|
| 새 AWS 서비스 IVS | 박스를 그린 영상을 한 화면으로 부드럽게 보여 주기(spec Q4) | 사진 연속은 영상 느낌이 약하고, S3 HLS는 지연 6~15초에 조각 관리를 직접 만들어야 함 |
| 외부 프로그램 ffmpeg | IVS가 요구하는 H.264 CBR RTMPS 송출 | 파이썬만으로 RTMPS 송출을 구현하는 것은 비현실적 |
| 외부 패키지 streamlink | YouTube 라이브 주소 얻기(로컬 PC) | 다른 방법은 차단 우회(금지)이거나 FrisseWind RTMP(승인 대기) |
