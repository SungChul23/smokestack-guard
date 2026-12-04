# 계약 — 대화 기록과 API 변경 (Spec 323)

## 1. API 변경 (에이전트 서버)

### POST /agent/ask
요청(추가 칸만):
```json
{"message": "그럼 SOx는?", "context": {"selectedTarget": "S1:1", "selectionChanged": false},
 "conversation_id": "<서버가 준 id 또는 생략>", "history": [ /* 대화 id가 없을 때만(첫 질문·로컬) */ ]}
```
응답(추가 칸): `"conversation_id": "<id>"` — 서버 저장이 켜졌을 때만 들어 있다. 화면은 받은 id를 보관하고 다음 질문에 보낸다. 서버가 새 대화를 시작했으면(남의 id·지워진 id 등) 다른 id가 온다.

규칙:
- 저장이 켜진 요청(운영 로그인 + `AGENT_CONVERSATION_STORE`가 `0`이 아님)에서는 `history`를 **쓰지 않는다**.
- `conversation_id`가 이 사용자 것이 아니거나 없으면, 오류 없이 새 대화를 만들어 그 id를 돌려준다.

### POST /agent/card
요청에 `"conversation_id"`(선택)와 `"summary"`(사용자에게 보인 요청 요약, 예 "가나에너지(주) 굴뚝 1 지금 NOx")를 더한다. 응답에 `"conversation_id"`. 카드 실행·두 후보 중 고른 것도 같은 형식의 턴으로 남긴다.

## 2. 답 요약 기록 (`app.message.evidence`, role=assistant)

```json
{
  "route": "ask",
  "plan": {"card": "value", "args": {"scope": "stack_selected", "period": "latest", "pollutant": "nox", "target": "S1:1"}},
  "result": {"status": "ok", "title": "가나에너지(주) 굴뚝 1", "n_rows": 1},
  "shown": [{"rank": 1, "id": "S1|1", "label": "가나에너지(주) 굴뚝 1", "value": 60.0}],
  "form": null,
  "pick": null,
  "next": {"card": "trend", "title": "24시간 추이"},
  "used_selection": "가나에너지(주) 굴뚝 1"
}
```
- `shown`: 결과에서 보여 준 대상 순서대로 최대 10개. `id`는 결과 행의 `stack_key`(없으면 `site_id`), `label`은 `subject`(없으면 사업장 이름), `value`는 그 도구의 핵심 값 하나(없으면 null).
- 폼 턴: `"form": {"card": "trend", "missing": ["scope"], "known": {"period": "h24"}}`.
- 두 후보 턴: `"pick": {"options": [{"id": "S2:1", "label": "…(아까 본 곳)"}, {"id": "S1:1", "label": "…(방금 고른 곳)"}], "chosen": null}`. 사용자가 고르면 다음 카드 턴의 `pick.chosen`에 고른 id·이름이 들어간다.
- 결과 표 전체 행·그래프 시계열은 넣지 않는다.

## 3. 직전 대화 글 (모델 맥락, 서버가 기록에서 만든다)

```
[화면에서 선택한 대상] 다라화학㈜ 굴뚝 1 · 직전 질문 뒤에 새로 고름
[직전 대상] 마바제철 주식회사 굴뚝 1
[앞서 본 대상] 가나에너지(주) 굴뚝 1, 가나에너지(주) 굴뚝 2
[직전 대화]
  사용자: 어제 NOx 제일 높은 곳 5곳
  모키: (도구 rank 호출 {…}) 결과: [ok] 전국 NOx 최댓값 높은 순서 · 보여 준 대상: 1. 가나에너지(주) 굴뚝 1 60.0 / 2. … 
  사용자: 그 굴뚝 24시간 추이
  모키: (폼으로 물음: trend, 빈 칸 scope, 말한 값 period=h24)
```
- 최근 3턴. 폼·후보 턴도 무엇을 물었는지 한 줄로 쓴다(빈 줄을 만들지 않는다).
- 질문 200자·호출 칸 300자·결과 700자 상한은 지금과 같다.

## 4. 저장 조건 요약

| 조건 | 저장 | 직전 대화 출처 |
|---|---|---|
| 운영 로그인, 스위치 켜짐 | 함 | 서버 기록 |
| `AUTH_DISABLED=1` 또는 sub=`local-dev` | 안 함 | 요청의 `history` |
| `AGENT_CONVERSATION_STORE=0` | 안 함 | 요청의 `history` |
| 저장·읽기 실패 | 그 턴 안 함 | 읽기 실패면 직전 대화 없음 |

## 5. 질의 기록의 Bedrock 호출 (`app.query_log.interpretation`·`tokens`, 2026-12-03)

한 턴에서 Bedrock을 부른 일을 모두 `interpretation` 배열에 `purpose`로 남긴다. 자유 입력과 카드가 같은 형식이다(`chat.bedrock_usage`).

| purpose | 언제 | 칸 |
|---|---|---|
| `tool_choice` | 자유 입력에서 모델이 도구를 고를 때(재시도 포함, 호출마다 한 줄) | n, tools, text |
| `compose` | 결과가 2개 이상 모두 정상일 때 연결 요약(시간 초과·실패도 남김) | by(model·template), tokens_in, tokens_out |
| `kb_retrieve` | 법령 검색에서 지식 기반 Retrieve(실패 포함) | status |
| `law_summary` | 법령 검색에서 찾은 조각을 모델이 요약 | model, tokens_in, tokens_out |
| `guardrail_input` | 가드레일 입력 검사 | action(NONE·DETECTED·BLOCKED·ERROR), ms |
| `guardrail_output` | 가드레일 출력 검사(on: model_text·compose·law_summary) | on, action |

- `tokens`는 모델 호출(도구 고르기·연결 요약·법령 요약)의 합이다. 가드레일·Retrieve는 토큰이 없어 줄 수로 센다.
- 법령 카드 중 고정 답(원문을 미리 정리한 답)은 호출이 없어 아무것도 남지 않는다. 카드 턴에서 법령 검색을 탄 경우만 `kb_retrieve`·`law_summary`·`guardrail_output`이 남는다.
- 예: 연결 요약이 코드 틀로 떨어진 비율 = `interpretation`에서 `purpose=compose`인 줄의 `by` 비율. 질문당 Bedrock 모델 호출 수 = `tool_choice`+`compose`+`law_summary` 줄 수.

## 6. 반응 신호(검토 후보, `app.message.evidence.signals`, 2026-12-03)

답이 원한 것이 아니었을 수 있다는 표시를 **그 답 행**에 붙인다. 말을 해석하지 않고(정규식으로 '이게 아닌데'를 잡지 않는다) 다음 행동의 구조만 본다. 실패로 단정하지 않는 검토 후보다(만족해서 이어 묻는 '값 → 추이'도 `refined`에 잡힌다). 표 구조는 바뀌지 않는다(evidence jsonb).

| kind | 언제 붙나 | 누가 |
|---|---|---|
| `refined` | 다음 턴이 **같은 대상**(`target_id`)인데 도구가 바뀜(같은 도구로 칸만 바꾼 것은 아님) | 서버(턴 저장 때) |
| `card_after` | 자유 입력 답 바로 뒤에 같은 대상으로 카드를 직접 실행 | 서버 |
| `abandoned` | 폼·두 후보를 띄웠는데 채우거나 고르지 않고 다른 질문 | 서버 |
| `rephrase` | 폼 답의 '다르게 묻기' 버튼 | 화면 → `POST /agent/signal` |
| `new_chat` | '새 대화' 버튼 | 화면 → `POST /agent/signal` |

- 우리가 권한 길을 따른 턴(출처 `pick`·`model`(폼 채움)·`next`(꼬리물기))은 신호가 아니다.
- 대상 비교를 위해 답 근거에 `target_id`(이 턴이 실행한 대상 '사업장id:굴뚝번호' 또는 사업장id)를 남긴다.
- `POST /agent/signal {conversation_id, kind}`: 본인 대화의 마지막 답에만 붙인다. 저장이 꺼졌거나(로컬) 남의 대화·모르는 kind면 `{"ok": false}`.
- 쓰는 법(주 1회): `SELECT c.conversation_id, m.seq, u.body_masked AS question, m.evidence->'signals' FROM app.message m JOIN app.message u ON u.conversation_id = m.conversation_id AND u.seq = m.seq - 1 JOIN app.conversation c USING (conversation_id) WHERE m.evidence ? 'signals'` → 사람이 보고 진짜 실패만 `scripts/eval_toolcall/hard/`로 옮긴다(보존 1달 전에).

## 7. 보고 뷰(QuickSight 등 BI, 마이그레이션 302, 2026-12-03)

jsonb를 풀지 않고 바로 집계하도록 펼친 뷰 3개. 원본 표는 바꾸지 않는다. 읽기 전용 역할 `tms_report`(로그인 없음)에 이 뷰들의 SELECT만 준다.

| 뷰 | 한 줄 | 주요 칸 |
|---|---|---|
| `app.v_agent_turn` | 답 한 턴(자유 입력·카드·차단) | day_kst, user_sub_hash, route, source, status, tool, n_results, lead_by, asked_form·asked_pick, n_signals·signal_kinds, **problem**(model_down·apology·signal·none), latency_ms, tokens_in·out, bedrock_model_calls, guardrail_calls, model_error, question_masked |
| `app.v_agent_signal` | 반응 신호 하나 | kind(refined·card_after·abandoned·rephrase·new_chat), from_tool→to_tool, at_kst, question_masked |
| `app.v_agent_daily` | 하루 | turns, users, conversations, ask·card·blocked, model_down·apology·signal 턴, signal_rate_pct, form_turns, lead_model·template, avg·p95 latency, Bedrock 모델 호출·가드레일 호출·토큰 합 |

- 답 행 ↔ 질의 기록은 답 근거의 `request_id`로 잇는다(2026-12-03부터 저장. 그 전 기록은 지연·토큰 칸이 비어 있다).
- 개인정보: 사용자는 해시만, 질문은 가린 글만. Cognito sub 원문·답 본문은 뷰에 없다.
- 운영 로그인 대화만 저장되므로(로컬·스위치 꺼짐 제외) 뷰도 운영 사용만 센다. 활동 로그(`agent_ask`·`agent_card`, OpenSearch)는 모든 질문을 남기지만 반응 신호는 없다.
- 보존: 대화 기록 정리(T033, 1달)를 켜면 뷰의 오래된 줄도 사라진다. 긴 추이가 필요하면 정리 전에 `v_agent_daily`를 날짜별로 따로 쌓는다(후속).
- **A의 팀 운영 현황판(spec 020)과의 관계**: 020의 D 탭(`tms_ops.agent_daily`)은 RDS가 아니라 서버 활동 로그(`/tms/app/agent`, `log_type=activity`)를 event별로 센다(`n_error` = `status=error`). 그래서 활동 로그를 이렇게 맞춘다.
  - 모델 실패로 답을 못 한 턴(`unavailable`)은 활동 로그 `status=error`(FR-13 전과 같은 값), 실제 답 상태는 `answer_status` 칸. `partial`은 일부라도 답했으므로 오류가 아니다.
  - 반응 신호는 저장될 때 활동 로그 한 줄 `event=agent_signal`(kind·route·tool, 질문 글 없음)로도 낸다 → 020 수집이 고칠 것 없이 날짜별 건수로 잡는다(종류별은 020 쪽에서 kind로 나누면 된다).
  - 이 뷰들은 020 읽기 계정 `tms_ops_reader`가 있으면 그 계정에도 SELECT를 준다(Quick RDS 데이터셋으로 붙일 때).
- QuickSight 연결(사람·A): QuickSight VPC 연결 → RDS 보안그룹 5432 허용, 비밀번호 로그인 사용자 생성 후 `GRANT tms_report TO <사용자>`(비밀번호는 Secrets Manager, 저장소에 두지 않는다). QuickSight 요금은 연결 전에 따로 확인한다.

## 8. 내 최근 대화 불러오기(2026-12-03, 후속 중 '불러오기'만)

| API | 응답 | 규칙 |
|---|---|---|
| `GET /agent/conversations` | `{enabled, items: [{conversation_id, title, started_at, last_at, turns}]}` | 본인 대화만, 최근 사용 순 최대 20개, 턴 없는 대화는 뺀다. 로컬·저장 꺼짐은 `enabled=false`, 빈 목록 |
| `GET /agent/conversations/{id}` | `{conversation_id, messages: [{seq, who, text, status, at, replays?, law?}]}` | 본인 대화가 아니거나 없거나 지워졌으면 **404**(있는지 여부도 알리지 않는다). 최근 40개 말풍선 |

- 제목은 첫 질문(가림, 60자). 말풍선 글은 저장한 가린 질문·답 문장이고, **표·그래프는 저장하지 않아 돌아오지 않는다**(다시 물으면 보인다). 화면은 불러온 뒤 그 대화 id로 이어 간다(직전 대화·[직전 대상]은 서버 기록에서 만든다).
- 화면: 에이전트 창 머리의 '최근 대화'(시계) 버튼 → 목록 → 고르면 지금 화면 대화를 비우고 그 대화를 되살린다. 보존 정리(T033)는 발표 뒤.

### 8.1 표 다시 보기(2026-12-03)

표·그래프 자료는 계속 저장하지 않는다. 대신 답마다 **실행 계획**과 **법령 근거 요약**을 남겨 불러온 대화에서 내역을 이어 보게 한다.

| 저장(답 행 `evidence`) | 내용 |
|---|---|
| `replays` | 조회 결과(ok·empty)마다 `{tool, args, title}`. 화면 선택으로 채운 대상 id까지 실제로 실행한 칸. 법령·폼·후보 턴은 없다. 최대 5개 |
| `law` | 법령 결과마다 `{title, rows: [{n, source, excerpt(160자)}] ≤5, notices ≤3}`. 요약 문장은 이미 답 문장에 있다 |

| API | 규칙 |
|---|---|
| `GET /agent/conversations/{id}` | 답 말풍선에 `replays: [{i, title}]`(번호·제목만, **계획은 화면에 보내지 않는다**), `law`(근거 표) |
| `POST /agent/conversations/{id}/replay` `{seq, i}` | 본인 대화의 그 답에서 i번째 계획을 서버가 꺼내 DB만 다시 조회한다 → `{result, text, details, note}`. 남의 대화·없는 번호는 404. **모델·문서 검색 호출 없음, 대화 기록·꼬리물기 없음** |

- 재현(2026-12-04 개정): 다시 보기는 **답했던 시각을 '지금'으로** 같은 계획을 다시 실행해 그때의 표를 재현한다(기간 종류와 상관없이). 그래서 다시 그린 표의 순서가 기록의 '보여 준 대상'(모델이 '3번째'를 찾는 목록)과 같다. 늦게 들어온 자료로 순서가 달라지면 `note`에 알린다(`replays[].shown_ids`와 비교). 지금 값은 다시 물으면 된다.
- 표 추적: 불러온 기록의 '보여 준 대상'은 고유 id로 정식 이름(겹치는 번호는 '15-2')을 다시 만들어 모델에게 보이고, 모델이 그 이름을 쓰면 이름 해석 없이 그 id로 실행한다(`_canonical_shown`, chat `_shown_targets`). 프롬프트 규칙 12: '그 표의 N번째·N위'는 그 목록의 순번.
- 화면: 불러온 조회 답 아래 '표 다시 보기' 버튼 → 누르면 그 말풍선 안에 표를 채우고 `note`를 작게 보인다. 법령 답은 불러오자마자 근거 표가 붙는다(다시 부르지 않음).


### 8.2 불러온 대화 이어 가기(결정 A, 2026-12-04)

옛 대화를 불러와 이어 물을 때 모델(Haiku)이 며칠 전의 '어제'·그때의 순위·어느 표인지를 해석하지 않게 한다.

| API | 규칙 |
|---|---|
| `POST /agent/conversations/{id}/resume` | 화면이 불러오기 직후 부른다. 상태의 `context_from_seq`를 지금 `next_seq`로 두고 `last_target`·`recent_targets`·`seen_tables`를 비운다. 본인 대화가 아니면 404 |
| `POST …/replay` | 다시 그린 표의 위 10행을 정식 이름(겹치는 번호는 '15-2')과 대상 id로 상태 `seen_tables`(최대 3개, 같은 제목은 갈아 끼움)에 남긴다 |

- 다음 질문의 맥락: `context_from_seq` 뒤의 턴만 직전 대화로 쓴다(기록은 같은 대화에 이어 쌓인다).
- 다시 본 표는 `[다시 본 표] (1) 제목(MM-DD HH:MM 기준): 1. … / 2. …`로 보인다. 모델이 그 이름을 쓰면 해석 없이 그 대상 id로 실행한다(정확 매칭).
- 다시 열지 않은 옛 표·옛 대화는 맥락에 들어가지 않는다. 사용자는 이름을 넣어 묻거나, 표를 다시 열어 가리킨다.
- 최근 대화 목록에서 지금 대화는 '지금 대화'로 표시하고 다시 불러오지 않는다(화면의 표·폼이 사라지지 않게).
