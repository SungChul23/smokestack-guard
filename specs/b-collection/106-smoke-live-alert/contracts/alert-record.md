# Contract: 경고 기록 (alerts/)

쓰는 쪽: 그 카메라의 작업자. 읽는 쪽: 경고 메일 Lambda. 버킷과 카메라 경로 규칙은 [spec 105 s3-layout.md](../../105-smoke-live-relay/contracts/s3-layout.md)를 따른다.

## 경로

```
smoke-live/<camera>/
├── alerts/<event_file>.json        # 작업자가 경고마다 한 번 씀. 덮어쓰지 않음
├── alerts-sent/<event_file>.json   # Lambda가 메일을 보낸 뒤 씀 (중복 방지 표시)
└── snapshots/<event_file>_alert.jpg  # 경고 순간 사진 (기존 snapshots/ 수명 주기 30일)
```

| 경로 | 쓰는 쪽 | 읽는 쪽 | 보관 |
|---|---|---|---|
| `alerts/` | 작업자 | Lambda | 보관(하루 수십 건 이하, 작음) |
| `alerts-sent/` | Lambda | Lambda | 보관(작음) |
| `snapshots/<…>_alert.jpg` | 작업자 | Lambda(서명 URL), API | 30일 |

- `alerts/`에만 S3 알림을 건다. `alerts-sent/`는 접두어가 달라 알림이 생기지 않는다.
- s3-layout.md의 경로 표에 `alerts/`·`alerts-sent/` 두 줄을 추가한다(이 spec의 구현 작업).

## alerts/<event_file>.json (schema_version 1)

```json
{
  "schema_version": 1,
  "type": "alert",
  "alert_id": "kooks2-pc-20261210T010000Z#7",
  "event_id": "kooks2-pc-20261210T010000Z#7",
  "run_id": "kooks2-pc-20261210T010000Z",
  "camera": "kooks2",
  "source": "Tata - Kooksfabriek 2",
  "start_at": "2026-12-10T07:39:31.500Z",
  "alert_at": "2026-12-10T07:39:41.500Z",
  "duration_s": 10.0,
  "max_area": 3.42,
  "conf_max": 0.611,
  "snapshot": "snapshots/kooks2-pc-20261210T010000Z_7_alert.jpg",
  "suppressed_since_last": 2,
  "time_source": "stream",
  "model": {"name": "S07", "conf": 0.30},
  "rule": {"min_duration_s": 10.0, "min_max_area_pct": 1.0, "cooldown_min": 10.0}
}
```

| 필드 | 형식 | 뜻 |
|---|---|---|
| `schema_version` | int | 1. 필드를 빼거나 뜻을 바꾸면 올린다 |
| `type` | str | 항상 `"alert"` |
| `alert_id` | str | 경고 ID = 이벤트 ID |
| `event_id`, `run_id` | str | spec 105 기록과 같은 ID |
| `camera` | str | 카메라 ID(`kooks1`, `kooks2`, `hoogovens67`). `upload.prefix`의 마지막 부분 |
| `source` | str | 카메라 이름(작업자 설정 `source.name`) |
| `start_at`, `alert_at` | str | UTC, ms 3자리, `Z`. `alert_at` = 조건을 넘은 프레임 시각 |
| `duration_s` | float | `alert_at − start_at`, 소수 1자리 |
| `max_area` | float | 경고 시점까지 최대 면적(화면 대비 %), 소수 2자리 |
| `conf_max` | float | 경고 시점까지 최고 신뢰도, 소수 3자리 |
| `snapshot` | str 또는 null | 카메라 앞부분을 뺀 상대 경로. 사진이 없으면 `null` |
| `suppressed_since_last` | int | 직전에 기록된 경고 이후 쿨다운으로 보내지 않은 경고 수 |
| `time_source` | str | `"stream"` 또는 `"receive"`(spec 105와 같음) |
| `model` | obj | 모델 이름, conf |
| `rule` | obj | 이 경고를 낸 경고 기준값 |

- 경로 안 값은 카메라 앞부분을 뺀 상대 경로다(spec 105와 같은 규칙). Lambda는 알림의 객체 키에서 `smoke-live/<camera>/`를 얻어 붙인다.
- Lambda는 이 표에 없는 필드를 읽지 않는다. 모르는 `schema_version`이면 처리하지 않고 실패로 넘긴다(DLQ로 가서 알람).

## alerts-sent/<event_file>.json

```json
{"alert_id": "kooks2-pc-20261210T010000Z#7", "sent_at": "2026-12-10T07:39:44.120Z", "message_id": "…"}
```

`message_id`는 SNS 발송 ID다. 이메일 주소는 넣지 않는다.
