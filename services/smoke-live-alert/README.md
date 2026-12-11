# smoke-live-alert — 연기 라이브 경고 메일 Lambda (spec 106)

라이브 작업자(spec 105)가 올린 경고 기록 `smoke-live/<camera>/alerts/<event_file>.json`을 받아, 메일을 만들어 SNS 토픽 `tms-smoke-live-alerts`의 이메일 구독자에게 보낸다.

- 경고 판정(지속·면적 기준, 카메라별 쿨다운)은 작업자가 한다. 이 Lambda는 거르지 않고 메일만 만든다.
- 형식: [경고 기록](../../specs/b-collection/106-smoke-live-alert/contracts/alert-record.md), [메일](../../specs/b-collection/106-smoke-live-alert/contracts/alert-email.md)
- 표준 라이브러리 + boto3만 쓴다.

## 흐름

```
S3 alerts/*.json 생성 → SQS tms-smoke-live-alert (실패 3번 → DLQ) → 이 Lambda → SNS → 이메일
```

레코드 하나 처리 순서:

1. 객체 키에서 `smoke-live/<camera>/`와 `<event_file>`을 얻는다. `alerts/…json`이 아니면 무시.
2. `alerts-sent/<event_file>.json`이 있으면 끝(중복).
3. 경고 기록을 읽고 `schema_version`을 확인(모르면 예외 → 재시도 → DLQ).
4. 사진이 있으면 1시간 서명 URL, 없으면 "없음".
5. 메일을 SNS로 발행.
6. `alerts-sent/<event_file>.json`을 쓴다.

## 파일

| 파일 | 내용 |
|---|---|
| `alert_mail.py` | 경고 기록 → (제목, 본문). 순수 함수 |
| `lambda_handler.py` | SQS 이벤트 처리, S3·SNS 호출 |
| `tests/` | 가짜 S3·SNS로 단위 테스트 (AWS 호출 없음) |

## 환경 변수

| 이름 | 뜻 | 예 |
|---|---|---|
| `BUCKET` | 연기 라이브 기록 버킷 | `smokestack-vision-live-952900391026` |
| `TOPIC_ARN` | 경고 메일 SNS 토픽 ARN | Terraform이 넣음 |
| `DASHBOARD_URL` | 메일에 넣을 관제 화면 주소. 비우면 그 줄을 뺌 | web-v3 CCTV 탭 |
| `PHOTO_URL_SECONDS` | 사진 서명 URL 유효 시간(초) | `3600` |

이메일 주소는 여기에 없다. 구독은 Terraform이 `TF_VAR_smoke_alert_email`로 만든다.

## 테스트

```powershell
cd services/smoke-live-alert
python -m pytest -q
```

## 실패분 재처리

(T031에서 작성: DLQ 확인 → 원인 고침 → SQS 콘솔 "DLQ 재드라이브" → 시험 기록 삭제는 사람이)
