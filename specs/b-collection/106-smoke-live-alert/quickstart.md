# Quickstart: 경고 이메일 확인 절차

spec: [spec.md](./spec.md). 형식은 [contracts/](./contracts/), 상태 규칙은 [data-model.md](./data-model.md).

## 0. 준비

- 인프라가 apply되어 있다(사람이 실행). 받는 사람이 SNS 구독 확인 메일의 링크를 눌렀다.
- 작업자 PC에 `smoke-worker` 프로필(작업자 사용자)이 있다.
- 비밀값(이메일 주소, 키)은 명령 기록이나 파일에 남기지 않는다.

## 1. 단위 테스트 (작업자, AWS 없이)

```powershell
cd smoke-video-analysis
.venv\Scripts\python -m pytest -q tests/test_live_alert.py tests/test_live_worker.py tests/test_live_config.py
```

확인할 것:

- 지속 9.5초·면적 5%, 지속 12초·면적 0.8% → 경고 없음. 지속 10초·면적 1% → 경고 1번(경계 포함).
- 한 이벤트에서 조건을 넘은 뒤 프레임이 더 와도 경고는 1번.
- 10분 안에 경고 3번 → 기록 1개, 다음 기록의 `suppressed_since_last = 2`.
- 다른 카메라 작업자는 서로 영향 없음(작업자 객체가 따로).
- `[alert] enabled = false`면 기록을 쓰지 않는다.

## 2. 단위 테스트 (Lambda, AWS 없이)

```powershell
.venv\Scripts\python -m pytest -q services/smoke-live-alert/tests
```

확인할 것: 메일 제목·본문이 contracts/alert-email.md 예시와 같다. 보낸 표시가 있으면 발송하지 않는다. 사진이 없으면 "사진: 없음". 모르는 `schema_version`이면 예외.

## 3. 로컬 끝까지 (업로드 없이)

```powershell
.venv\Scripts\python scripts/run_live_worker.py --config config/live_worker_kooks2.toml --no-upload
```

녹화본을 실시간 속도로 넣어, 로컬 출력 폴더에 `alerts/<event_file>.json`과 `snapshots/<event_file>_alert.jpg`가 생기는지 본다. 화면용 `events/` 기록은 전과 같아야 한다.

## 4. AWS 끝까지 (시험 경고 하나)

1. 시험용 경고 기록을 만든다(`camera`는 실제 카메라 ID, `alert_id`는 `test-<날짜>#1`처럼 실제 실행과 겹치지 않게).
2. 작업자 프로필로 `smoke-live/<camera>/alerts/test-<날짜>_1.json`에 올린다.
3. 기대: 2분 안에 메일 1통. 제목·본문이 계약과 같고, 사진 링크(시험이면 "없음")가 맞다. `alerts-sent/test-<날짜>_1.json`이 생긴다.
4. 같은 파일을 한 번 더 올린다. 기대: 메일이 다시 오지 않는다(SC-002).
5. 시험 파일은 사람이 콘솔에서 지운다(작업자·Lambda에는 지우기 권한이 없다).

## 5. 실패 경로

1. `schema_version`을 99로 바꾼 시험 기록을 올린다.
2. 기대: Lambda가 3번 실패 → DLQ에 메시지 1개 → 10분 안에 운영 알림(`tms-collector-alerts`) 메일.
3. 재처리: 원인을 고친 뒤 SQS 콘솔의 "DLQ 재드라이브"로 원래 대기열에 되돌린다. 확인 후 시험 기록을 지운다.

## 6. 첫 24시간 운영 (SC-006)

- 카메라 3대 작업자에 `[alert] enabled = true`로 켠다.
- 하루 뒤 카메라별 메일 수와, 사진으로 본 진짜 연기 비율을 [104 판단 메모](../104-smoke-video-sam2/results/decision-memo.md) 또는 이 spec 폴더의 메모에 적고, 기준값을 다시 정한다.
