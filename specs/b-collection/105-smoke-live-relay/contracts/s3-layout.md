# Contract: 실시간 연기 분석 S3 경로

버킷: `smokestack-vision-live-952900391026`(A가 `tms-smoke-live` 스택으로 만듦, PR #121. 원본 TMS 버킷 `smokestack-tms-raw-952900391026`과 분리. 원본 버킷에는 수명 주기 규칙을 두지 않는다는 팀 규칙 때문에 사진 30일 삭제를 같은 버킷에 둘 수 없다).

```
smoke-live/
├── status/latest.json                         # heartbeat, 5초마다 덮어씀
├── runs/<run_id>/run.json                     # 실행 정보, 시작 때 한 번
├── runs/<run_id>/series/<YYYYMMDDTHHMM>.jsonl  # 분 단위 시계열, 그 분 동안 1초마다 덮어씀
├── events/<event_file>.json                   # 이벤트, 확정·종료 때 덮어씀 (event_id의 #은 _)
├── snapshots/<event_file>.jpg                 # 경보 장면 사진
└── control/viewers/<view_session_id>.json     # 시청 신호 (API가 씀)
```

| 경로 | 쓰는 쪽 | 읽는 쪽 | 보관 |
|---|---|---|---|
| `status/` | 작업자 | API | 덮어씀(1개) |
| `runs/` | 작업자 | API | 보관(작음). 정리 필요 시 후속 |
| `events/` | 작업자 | API | 보관 |
| `snapshots/` | 작업자 | API(회원에게 짧은 서명 URL) | **30일** 수명 주기 |
| `control/viewers/` | API | 작업자 | **1일** 수명 주기 |

- 버킷은 공개 접근 차단, 서버 측 암호화(SSE-S3), 버전 관리 없음(덮어쓰기가 잦은 작은 파일).
- 회원 화면에 사진을 보여 줄 때 API가 몇 분짜리 서명 URL을 만든다(버킷을 공개하지 않음).
- `events/`는 확정 시각 순으로 찾기 위해 API가 목록(`ListObjectsV2`)과 `LastModified`를 쓴다. 이벤트가 하루 수십 건이라 충분하다. 많아지면 날짜 접두어를 추가하는 것은 `schema_version` 변경 없이 경로 규칙 개정으로 한다(이 문서 수정 + D 알림).
