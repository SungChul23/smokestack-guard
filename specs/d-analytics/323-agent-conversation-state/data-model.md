# Data Model — Spec 323

기존 표(마이그레이션 004)에 칸을 더한다. 새 마이그레이션 `services/dashboard-load/migrations/301_conversation_state.sql`(D 작성, 번호는 D 대역 301~400, 사람이 `run_dashboard_load.py migrate`로 적용). 권한은 004의 `GRANT … ON ALL TABLES IN SCHEMA app TO tms_app`가 이미 있다(새 표를 만들지 않으므로 GRANT 추가 없음).

## app.conversation (대화)

| 칸 | 형 | 기존/추가 | 뜻 |
|---|---|---|---|
| conversation_id | text PK | 기존 | 서버가 만든 추측 불가 id |
| user_sub | text NOT NULL | 기존 | 검증한 Cognito sub |
| started_at, last_at | timestamptz | 기존 | 시작·마지막 턴 시각 |
| **next_seq** | integer NOT NULL DEFAULT 0 | 추가 | 다음 턴 번호(질문·답 두 칸씩 늘림) |
| **state** | jsonb NOT NULL DEFAULT '{}' | 추가 | 대화 상태(아래) |

- 색인 추가: `(user_sub, last_at DESC)` — 보존 정리와 후속 "내 최근 대화"용.
- `state` 모양:
```json
{"last_target": {"id": "S1:1", "label": "가나에너지(주) 굴뚝 1"},
 "last_period": "yesterday", "last_pollutant": "nox", "last_tool": "value",
 "recent_targets": [{"id": "S2:1", "label": "다라화학㈜ 굴뚝 1"}, {"id": "S1:1", "label": "가나에너지(주) 굴뚝 1"}]}
```
  - `recent_targets`: 최근 순, 중복 없이 최대 5개. 이름으로 부른 대상은 서버가 찾은 id로 바꿔 넣고, 못 찾으면 `{"id": null, "label": 이름}`.
  - 갱신: 답이 대상 하나를 실행했으면 `last_target`·`recent_targets`, 기간·물질 칸이 있으면 `last_period`·`last_pollutant`. 폼·차단·오류 턴은 상태를 바꾸지 않는다.

## app.message (턴 기록, 한 턴 = 행 2개)

| 칸 | 형 | 기존/추가 | 뜻 |
|---|---|---|---|
| conversation_id, seq | PK | 기존 | seq: 질문 2k, 답 2k+1 |
| role | text | 기존 | `user` · `assistant` |
| body_masked | text | 기존 | 질문: 가린 원문 / 답: 코드가 만든 답 문장(가림 한 번 더) |
| evidence | jsonb | 기존 | 질문: `{selected, source}` / 답: `contracts/conversation-record.md`의 답 요약 |
| status | text | 기존 | 답의 상태: ok · form · needs_input · refused · blocked · apology · error |
| created_at | timestamptz | 기존 | |

## app.query_log (질의 기록)

| 칸 | 형 | 기존/추가 | 뜻 |
|---|---|---|---|
| request_id | text PK | 기존 | 서버 요청 id(활동 기록과 같은 값) |
| user_sub_hash | text | 기존 | sub의 해시(분석용, 원 sub 아님) |
| question_masked | text | 기존 | 가린 질문 |
| interpretation | jsonb | 기존 | 모델이 고른 도구·칸(호출마다), 재시도·사과 여부 |
| route | text | 기존 | `ask` · `card` · `blocked` |
| latency_ms | jsonb | 기존 | `{total, model, db}` |
| tokens | jsonb | 기존 | `{in, cache_read, out}` |
| **conversation_id** | text NULL | 추가 | 대화와 잇기(로컬·저장 꺼짐이면 NULL) |

## 보존 정리 (발표 뒤 구현)
```sql
DELETE FROM app.message m USING app.conversation c
 WHERE m.conversation_id = c.conversation_id AND c.last_at < now() - interval '30 days';
DELETE FROM app.conversation WHERE last_at < now() - interval '30 days';
DELETE FROM app.query_log WHERE created_at < now() - interval '30 days';
```

## 화면 보관 (sessionStorage, 키 `moki.chat.v1`)
```json
{"sub": "<로그인 sub>", "conversationId": "…", "messages": [ /* 최근 40개, summary.series·chart.stacks 제외 */ ]}
```
- 읽을 때 `sub`가 지금 사용자와 다르면 지운다. 로그아웃·"새 대화"에 지운다.
