# Contract: 실시간 연기 분석 S3 경로

버킷: `smokestack-vision-live-952900391026`(A가 `tms-smoke-live` 스택으로 만듦, PR #121. 원본 TMS 버킷 `smokestack-tms-raw-952900391026`과 분리. 원본 버킷에는 수명 주기 규칙을 두지 않는다는 팀 규칙 때문에 사진 30일 삭제를 같은 버킷에 둘 수 없다).

**카메라마다 앞부분을 나눈다(2026-12-09, 카메라 3대).** `<camera>`는 아래 카메라 ID이고, 그 아래 구조는 카메라마다 같다. 카메라끼리 파일을 공유하지 않는다.

| 카메라 ID | 카메라 (FrisseWind YouTube 라이브) | spec 104에서의 위치 |
|---|---|---|
| `kooks1` | Tata - Kooksfabriek 1 | 평가셋(kooks_1_val, heldout_v2) → 시연 결과를 학습에 쓰지 않음 |
| `kooks2` | Tata - Kooksfabriek 2 | 학습 카메라(ft_train/ft_val) |
| `hoogovens67` | Tata - Hoogovens 6&7 | 평가셋(heldout_v2) → 시연 결과를 학습에 쓰지 않음 |

카메라 ID는 영문 소문자·숫자만 쓴다(경로·API 값으로 그대로 쓰므로).

```
smoke-live/<camera>/
├── status/latest.json                         # heartbeat, 5초마다 덮어씀
├── runs/<run_id>/run.json                     # 실행 정보, 시작 때 한 번
├── runs/<run_id>/series/<YYYYMMDDTHHMM>.jsonl  # 분 단위 시계열, 그 분 동안 1초마다 덮어씀
├── events/<event_file>.json                   # 이벤트, 확정·종료 때 덮어씀 (event_id의 #은 _)
├── snapshots/<event_file>.jpg                 # 경보 장면 사진
├── snapshots/<event_file>_alert.jpg           # 경고 순간 사진 (spec 106)
├── alerts/<event_file>.json                   # 경고 기록, 경고마다 한 번 씀·덮어쓰지 않음 (spec 106)
├── alerts-sent/<event_file>.json              # 경고 메일을 보낸 표시 (spec 106, Lambda가 씀)
└── control/viewers/<view_session_id>.json     # 시청 신호 (API가 씀)
```

| 경로 (`smoke-live/<camera>/` 아래) | 쓰는 쪽 | 읽는 쪽 | 보관 |
|---|---|---|---|
| `status/` | 그 카메라의 작업자 | API | 덮어씀(1개) |
| `runs/` | 그 카메라의 작업자 | API | 보관(작음). 정리 필요 시 후속 |
| `events/` | 그 카메라의 작업자 | API | 보관 |
| `snapshots/` | 그 카메라의 작업자 | API(회원에게 짧은 서명 URL), 경고 메일 Lambda(1시간 서명 URL) | **30일** 수명 주기 |
| `alerts/` | 그 카메라의 작업자 | 경고 메일 Lambda (S3 알림) | 보관(작음). 형식: [spec 106 alert-record.md](../../106-smoke-live-alert/contracts/alert-record.md) |
| `alerts-sent/` | 경고 메일 Lambda | 경고 메일 Lambda (중복 방지) | 보관(작음) |
| `control/viewers/` | API | 그 카메라의 작업자 | **1일** 수명 주기 |

- 기록 안의 경로(이벤트의 `snapshot` 등)는 **카메라 앞부분을 뺀 상대 경로**다(`snapshots/<event_file>.jpg`). API가 `smoke-live/<camera>/`를 붙여 읽는다. 그래서 기록 형식(`schema_version` 1)은 바뀌지 않는다.
- 작업자는 카메라마다 하나씩 따로 실행하고, 설정의 `upload.prefix = "smoke-live/<camera>/"`로 경로를 나눈다. **업로드 대기열 폴더(`spool.dir`)도 카메라마다 달라야 한다**(대기열 파일에는 앞부분을 뺀 경로가 들어 있어, 같은 폴더를 쓰면 다른 카메라 경로로 올라갈 수 있다).
- 수명 주기 규칙은 앞부분(prefix)으로만 거를 수 있어 `smoke-live/*/snapshots/` 같은 와일드카드가 안 된다. 인프라(A)는 카메라 목록마다 `snapshots/` 30일·`control/viewers/` 1일 규칙을 만든다.
- 2026-12-09 이전 카메라 1대 경로(`smoke-live/status/...` 등)는 쓰지 않는다. 그때 기록은 시험 기록이라 옮기지 않는다.

- 버킷은 공개 접근 차단, 서버 측 암호화(SSE-S3), 버전 관리 없음(덮어쓰기가 잦은 작은 파일).
- 회원 화면에 사진을 보여 줄 때 API가 몇 분짜리 서명 URL을 만든다(버킷을 공개하지 않음).
- `events/`(카메라별)는 확정 시각 순으로 찾기 위해 API가 목록(`ListObjectsV2`)과 `LastModified`를 쓴다. 이벤트가 하루 수십 건이라 충분하다. 많아지면 날짜 접두어를 추가하는 것은 `schema_version` 변경 없이 경로 규칙 개정으로 한다(이 문서 수정 + D 알림).
