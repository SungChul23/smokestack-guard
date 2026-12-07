# Data Model: spec 326

## 그래프 상태 (한 질문 안에서만 산다. 저장하지 않는다)

| 칸 | 뜻 |
|---|---|
| `question` | 가린 뒤의 질문 글 |
| `context` | 맥락 줄(직전 대화, [직전 대상], [보여 준 대상], [본 대상 순서], [다시 본 표], [날짜표]). 지금 `load_context`의 결과 |
| `known` | 보인 이름과 대상 id의 짝(`targets.Known`) |
| `prev_domain` | 직전 턴을 처리한 분야(대화 상태에서 읽음, 없으면 null) |
| `domains` | Supervisor가 고른 분야 목록(최대 3) |
| `route_by` | `fixed`(고정 계획), `code`, `model`, `fallback`(안전망), `follow`(이어지는 질문) |
| `calls` | Agent들이 고른 도구 호출(풀어 낸 뒤의 `{tool, args}`) |
| `passed` | 넘기기가 일어났는지(질문당 최대 1회) |
| `results`, `out` | 지금 `ask()`가 만드는 결과와 답(바뀌지 않음) |

## 그래프

```
guard ──차단──────────────────────────────────────────┐
  │                                                   │
fixed ──아는 말(전체 상태·준비 중·범위 밖·변경 요청)──→ execute
  │
supervisor ──Send(분야별, 최대 3)──→ agent[data|decision|law|general|video]
                                        │ pass → agent[general] (1회)
                                        ▼
                                     execute(기존 plan_call·then)
                                        ▼
                                     report(기존 compose·연결 요약·QA 검사)
                                        ▼
                                     save(기존 conversation_store) ←──┘
```

- `video` 노드는 모델을 부르지 않고 '준비 중' 고정 답을 낸다.
- `AGENT_ORCH=off`면 `guard → legacy(지금의 ask 전체) → save`로 돈다.

## 기록에 더하는 것 (기존 형식에 칸만 추가)

- `app.message.evidence.orch`: `{"domains": [...], "by": "code|model|fallback|follow|fixed", "agents": [...], "passed": false}`
- `app.conversation.state.last_domain`: 직전 턴을 처리한 분야. 이어지는 질문에 쓴다. 불러오기(resume) 때는 지운다.
- `app.query_log.interpretation[]`: 분류 호출은 `{"purpose": "tool_choice", "stage": "route"}`, Agent 호출은 `{"purpose": "tool_choice", "stage": "<분야>"}`.
- 표와 뷰는 바꾸지 않는다. 마이그레이션도 없다.
