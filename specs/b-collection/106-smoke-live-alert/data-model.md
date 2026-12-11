# Data Model: 굴뚝 연기 라이브 경고 이메일

spec: [spec.md](./spec.md), 결정 근거: [research.md](./research.md). 파일 형식은 [contracts/alert-record.md](./contracts/alert-record.md), 메일 형식은 [contracts/alert-email.md](./contracts/alert-email.md).

## 1. 경고 기준 (Alert Rule) — 작업자 설정

작업자 설정 파일(`config/live_worker_<camera>.toml`)에 새 표 `[alert]`를 둔다. 없으면 기본값.

| 이름 | 형식 | 기본값 | 검사 |
|---|---|---|---|
| `enabled` | bool | `false` | `true`일 때만 경고를 판정하고 기록을 쓴다(`--no-upload`면 `--local-dir`에 같은 경로로) |
| `min_duration_s` | float | `10.0` | > 0 |
| `min_max_area_pct` | float | `1.0` | 0 < 값 ≤ 100 (화면 대비 %) |
| `cooldown_min` | float | `10.0` | ≥ 0 (0이면 쿨다운 없음) |

- 기본값이 `enabled = false`인 이유: 업로드를 켠 기존 작업자가 설정을 바꾸지 않았는데 메일이 나가기 시작하지 않게 한다.
- 비밀값 검사(`_check_secrets`)는 기존 설정과 같이 적용된다. 받는 사람 이메일은 작업자 설정에 두지 않는다.

## 2. 진행 중 이벤트의 경고 상태 — 작업자 메모리

`LiveSession`이 확정된 이벤트마다 둔다.

| 필드 | 뜻 |
|---|---|
| `start` | 이벤트 시작 시각(epoch 초, 확정 기록의 `start_at`과 같음) |
| `max_area` | 확정 순간 면적부터 시작해 이후 프레임 면적의 최댓값(%) |
| `conf_max` | 같은 구간 최고 신뢰도 |
| `alerted` | 이 이벤트에서 경고를 이미 판정했는지(보냈든 쿨다운으로 셌든) |

상태 변화:

```
확정(confirmed) ──▶ 감시 중 ──(지속 ≥ min_duration_s 이고 max_area ≥ min_max_area_pct)──▶ 판정됨(alerted)
       │                │                                                              │
       │                └──(조건 전에 종료)──▶ 끝 (경고 없음)                           └──▶ 종료 때 상태 지움
```

- 판정은 이벤트당 한 번. 판정 뒤 쿨다운에 따라 "보냄" 또는 "셈"으로 갈린다(§3).
- 판정은 **그 프레임에 연기가 보일 때(면적 > 0)만** 한다. 조건을 넘은 순간의 프레임이 이벤트 끊김 허용 구간(`m_off`)이라 연기가 없으면, 연기가 다시 보이는 다음 프레임까지 미룬다. 경고 사진은 판정 프레임으로 그리므로, 이렇게 해야 사진에 항상 연기 마스크가 들어간다. 다시 보이지 않고 이벤트가 끝나면 경고 없이 끝난다. (12-11 라이브에서 테두리만 있는 경고 사진이 나와 추가)

## 3. 카메라 쿨다운 상태 — 작업자 메모리

작업자 하나 = 카메라 하나라서 작업자당 하나다.

| 필드 | 뜻 |
|---|---|
| `last_sent_at` | 마지막으로 경고 기록을 쓴(= 메일을 보낼) 경고 시각. 처음엔 없음 |
| `suppressed` | `last_sent_at` 뒤 쿨다운으로 보내지 않은 경고 수 |

판정 규칙 (경고 시각 `t`):

1. `last_sent_at`이 없거나 `t − last_sent_at ≥ cooldown_min × 60` → **보냄**: 경고 기록에 `suppressed_since_last = suppressed`를 싣고, `last_sent_at = t`, `suppressed = 0`.
2. 아니면 → **셈**: `suppressed += 1`, 기록하지 않음.

- 기준 시각은 경고 시각(stream 시각)이다. 업로드가 늦어져도 쿨다운이 흔들리지 않는다.
- 작업자를 다시 켜면 비워진다(spec Edge Cases에서 받아들임).
- 쿨다운 중에 생긴 마지막 경고들은 다음 경고가 생길 때까지 메일로 알려지지 않는다. 그 사이 화면 기록에는 모두 남는다.

## 4. 경고 기록 (Alert) — S3, 한 번 쓰고 바꾸지 않음

경로: `smoke-live/<camera>/alerts/<event_file>.json`. 필드는 [contracts/alert-record.md](./contracts/alert-record.md).

- 경고 ID = 이벤트 ID(`<run_id>#<n>`). 파일 이름의 `#`은 `_`(spec 105와 같음).
- 업로드는 기존 업로드 대기열(spool)을 타서, 끊겼다 다시 연결되면 올라간다. 같은 파일을 두 번 올려도 내용은 같다.

## 5. 보낸 표시 (Sent Marker) — S3, Lambda가 씀

경로: `smoke-live/<camera>/alerts-sent/<event_file>.json`. 내용: `{"alert_id", "sent_at", "message_id"}`(SNS 발송 ID). 중복 메일 방지용(research R6). 사람이 읽을 일은 없다.

## 6. 경고 메일 (Alert Email)

경고 기록 하나 → 메일 한 통. 형식은 [contracts/alert-email.md](./contracts/alert-email.md).

## 7. 실패분 (DLQ 메시지)

메일 작성 단계에서 3번 받고도 처리하지 못한 SQS 메시지(S3 알림 원문). 14일 보관. 재처리 방법은 [quickstart.md](./quickstart.md) §5.
