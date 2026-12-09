# Quickstart: 실시간 연기 분석 시연 검증

[spec.md](spec.md)의 성공 기준을 직접 확인하는 순서다. 구현 코드는 [tasks.md](tasks.md)를 따른다.

## 준비

- 작업자 PC: `smoke-video-analysis/.venv`(Python 3.12), S07 가중치(`runs/ijmond_seg_s07_neg300/weights/best.pt`), `streamlink`, ffmpeg(PATH에 있음).
- AWS(A가 `tms-smoke-live` 스택으로 만듦, PR #121): IVS 채널, 기록 버킷, 작업자 IAM 사용자 `tms-smoke-live-worker`의 AWS 프로필(`smoke-worker`, 접근 키는 A가 따로 전달), SSM 송출 키. 확인: `aws sts get-caller-identity --profile smoke-worker`가 `.../user/tms-smoke-live-worker`.
- 설정: `config/live_worker.example.toml`을 복사해 `config/live_worker.toml`(커밋 안 함)에 작업자 이름, 카메라 주소, 버킷, 프로필 이름을 넣는다. 비밀값은 넣지 않는다.

## 시나리오 1 — 로컬만 (AWS 없이)

1. `python -m pytest -q`가 모두 통과한다.
2. 가짜 입력(합성 영상을 실시간 속도로 반복)으로 작업자를 **업로드·송출 끔** 설정으로 실행한다.
3. **기대**: 화면 창에 마스크가 그려진 영상이 30fps로 보이고, 연기 구간에서 경보가 콘솔에 뜬다. 로컬 대기열 폴더에 계약 형식의 파일이 쌓인다([contracts/live-records.md](contracts/live-records.md)와 필드 비교).

## 시나리오 2 — YouTube 수신과 주소 갱신

1. 카메라 주소로 작업자를 실행한다(업로드·송출 끔).
2. **기대**: 720p 프레임을 받는다. 로그에 주소 만료 시각(약 6시간 뒤)과 "만료 30분 전 갱신 예정"이 보인다.
3. 만료 시각 설정을 일부러 5분 뒤로 줄여 실행하고, 5분 안에 새 주소로 바뀌는지, 그 사이 이벤트가 `gap`으로 끊기지 않는지 본다.

## 시나리오 3 — 원본 시각

1. 작업자를 10분 실행하고, 영상 왼쪽 위에 찍힌 카메라 시계와 heartbeat의 `last_frame_at`을 비교한다.
2. **기대**: 차이 2초 이내, `time_source = "stream"`, `lag_seconds`가 10~40초.

## 시나리오 4 — S3 기록과 끊김 복구 (SC-004)

1. 업로드를 켜고 실행한다. `status/latest.json`이 5초마다 바뀌는지 본다.
2. 경보가 난 뒤 PC 네트워크를 1분 끊었다 되살린다.
3. **기대**: 끊긴 동안 로컬 대기열에 쌓였다가 되살리면 올라간다. S3의 시계열 분 파일에 빠진 줄 0, 같은 이벤트 파일이 하나뿐(중복 0).

## 시나리오 5 — 시청 시에만 송출 (SC-009)

1. 송출을 켜고 실행한다. 시연 페이지를 열지 않은 채 10분 둔다.
2. **기대**: heartbeat `broadcasting = false`, IVS 콘솔에서 채널이 "오프라인".
3. 시연 페이지를 연다. **기대**: 20초 안에 영상 시작, 마스크가 겹쳐 보임, 지연 5초 이내(영상 위 카메라 시계와 작업자 화면 비교).
4. 페이지를 닫는다. **기대**: 약 3분 뒤 송출이 멈춘다.

## 시나리오 6 — 상태 표시 (SC-002)

1. 작업자를 끈다. **기대**: 30초 안에 페이지가 "분석 일시 중지".
2. 다시 켠다. **기대**: 10초 안에 "실시간 분석 중", 새 `run_id`.

## 시나리오 7 — 2시간 무인 운영 (SC-003)

작업 스케줄러로 실행해 2시간 둔다. **기대**: 재시작 0회 또는 자동 재시작 후 정상, 경보 기록 손실 없음, CPU 사용률이 계속 늘지 않음.

## 저장소 점검 (SC-005)

`git status`에 `config/live_worker.toml`, 대기열 폴더, 영상·사진·키가 없어야 한다(`.gitignore` 확인).
