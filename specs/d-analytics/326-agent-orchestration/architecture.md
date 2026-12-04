# 에이전트 아키텍처 (2026-12-04, spec 326 구현 반영)

12-03 흐름도(바탕화면 `에이전트_흐름_분석_20261203.md`)를 바탕으로 바뀐 곳만 표시했다.

| 표시 | 뜻 |
|---|---|
| 🆕 | 새로 생김 |
| ✏️ | 바뀜 |
| ❌ | 없어짐 |

| 배지 | 뜻 |
|---|---|
| 🔵 | 정규식·코드 규칙 |
| 🟠 | Bedrock 모델 호출 |
| 🟢 | DB·지식 기반 |
| ⚪ | 코드 |
| 🛡️ | 가드레일 |
| 🟣 | 카드 실행 |

## 1. 전체

```mermaid
flowchart LR
  U([사용자]) --> W[화면: 에이전트 창]
  W -- 카드 선택 + 폼 --> C["POST /agent/card<br/>🟣 계획 그대로 실행<br/>(모델 호출 없음)"]
  W -- 자유 입력 --> RL{"🆕 ⚪ 호출 상한<br/>분당 10 · 하루 200"}
  RL -->|넘음| LM[["🆕 안내 + 카드 버튼<br/>status=limited · 모델 호출 없음"]]
  RL -->|통과| A["POST /agent/ask<br/>✏️ 🟠 오케스트레이션<br/>Supervisor → 전문 Agent"]
  W -- 지난 대화 불러오기 --> RS["🆕 POST /resume<br/>옛 턴은 맥락에서 뺌"]
  W -- 표 다시 보기 --> RP["🆕 POST /replay<br/>답한 시각 기준으로 다시 계산"]
  C --> T[["⚪ 도구 실행<br/>🟢 RDS 조회 / 법령 / 🆕 AI 판정"]]
  A --> T
  RP --> T
  T --> R["⚪ 코드가 답 문장 + 표<br/>✏️ 결과 하나여도 요약 한 줄"]
  R --> W
  POOL[("🆕 🟢 연결 풀 1~5<br/>조회 순간에만 빌림")] -.- T
```

- ❌ 화면 선택: 화면이 고른 굴뚝을 서버에 보내지 않는다(spec 325). 서랍의 '이 굴뚝으로 묻기'로 열 때만 입력칸에 회색 제안으로 보인다.
- 🆕 AI 판정: `ml.decision`·`ml.explanation`을 읽는 도구 2개(spec 324). 판정은 규칙 파일이 정한 결과를 읽기만 한다.

## 2. 자유 입력(`/agent/ask`): 오케스트레이션

```mermaid
flowchart TD
  S([질문 도착]) --> L["🟢 대화 기록<br/>직전 3턴 · [직전 대상] · ✏️ [본 대상 순서] · 🆕 [다시 본 표]<br/>🆕 불러온 대화면 옛 턴 제외"]
  L --> G1{"🔵 ① 정규식 가드"}
  G1 -->|탈옥·주입·스팸| X1[[거절 문장]]
  G1 -->|인사·잡담| X2[[고정 답]]
  G1 -->|통과| G2{"🛡️ ② 가드레일 입력"}
  G2 -->|차단| X1
  G2 -->|통과| FX{"🆕 🔵 ③ 고정 계획<br/>아는 말만"}
  FX -->|막연한 전체 상태| FP["초과 + 근접 + 미수신<br/>모델 호출 없음"]
  FX -->|준비 중 · 범위 밖 · 기록 변경 요청| X3[[고정 안내]]
  FX -->|그 밖| SV{"🆕 ④ Supervisor<br/>분야 정하기"}
  SV -->|"🔵 분야 말이 있음<br/>(법·의무 / 판정·예측 / 초과·값·순위 / 영상)"| SEND
  SV -->|🔵 분야 말 없는 이어지는 질문| PREV[직전 턴의 분야]
  SV -->|모름| SM["🟠 분류 호출<br/>도구 1개 · 규칙 1줄 (약 340자)"]
  SM -->|실패·other| GEN
  SM --> SEND
  PREV --> SEND
  SEND{{"🆕 Send: 분야별 Agent 동시 호출<br/>최대 3개"}}
  SEND --> DA["🟠 데이터 Agent<br/>q(attention·rank·value·trend…13) + 폼<br/>규칙 9줄 · 지금의 약 10%"]
  SEND --> DE["🟠 판정 Agent<br/>q(decision_status·forecast) + 폼<br/>약 8%"]
  SEND --> LA["🟠 법령 Agent<br/>search_law · 약 2%"]
  SEND --> VI[["영상: '준비 중'<br/>K-TMS 도구와 격리"]]
  DA -->|pass| GEN["🟠 일반 Agent (안전망)<br/>도구 전체를 q 하나로 · 1회만"]
  DE -->|pass| GEN
  LA -->|pass| GEN
  DA --> UW
  DE --> UW
  LA --> UW
  GEN --> UW
  UW["🆕 ⚪ q 풀기<br/>q(tool=value, …) → value(…)<br/>빠진 scope·period=date·폼 칸 채우기"] --> K{"⚪ ⑤ 호출 검사<br/>(기존 check_calls)"}
  K -->|문제| RT{다시 시켰나?}
  RT -->|아니오| UW2[같은 Agent 1회 재시도]
  RT -->|예| X4[[사과 + 부분 결과]]
  K -->|통과| TL["⚪🟢 ⑥ 도구 실행<br/>🆕 같은 화면 번호는 '15-2'로 구분"]
  FP --> TL
  TL --> B{결과}
  B -->|폼·후보| F[[폼 / 후보 버튼]]
  B -->|2개 이상 모두 정상| CP["🟠 ⑦ 연결 요약 + ⚪ 검사"]
  B -->|그 밖| O
  CP --> O["⚪ ⑧ 출력 조립<br/>✏️ 결과 하나여도 코드 한 줄 요약"]
  O --> SVE["🟢 ⑨ 저장<br/>🆕 evidence.orch(분야·분류 방식·넘기기)"]
  SVE --> E([화면])
```

**켜기·끄기**
- 기본으로 이 흐름으로 돈다.
- `AGENT_ORCH=0`이면 ③④와 Agent 나누기를 건너뛰고 12-03 경로(도구 17개 + 규칙 13개를 한 번에)로 되돌린다.
- 실제 모델 측정(SC-007: 15문항 13/15 이상, 질문당 비용은 LangGraph 기본 구조의 1/3 이하)으로 확인한다. 못 미치면 되돌리고 고친다.

**구현 위치**
- `app/orch/graph.py`(Orchestrator, StateGraph + Send), `prompts.py`(규칙·축약 도구), `route.py`(고정 계획·코드 분류)
- `chat._ask`는 도구 고르기 한 곳만 `orch.step()`으로 바꿔 부른다. ⑤ 이후는 같은 코드다.
- 🆕 **한 번 더 고르기**: 이름 찾기(find)를 실행하면 그 Agent에게만 결과를 주고 1회 더 고르게 한다(research 11 R1).

### 12-03 대비 변경점

| 단계 | 12-03 | 지금 |
|---|---|---|
| 맥락 | 화면 선택 + 직전 3턴 + [직전 대상]·[앞서 본 대상] | ❌ 화면 선택. ✏️ [본 대상 순서](처음 본 순서). 🆕 [다시 본 표]. 🆕 불러온 대화의 옛 턴은 제외 |
| 고정 계획 | 없음(규칙 4가 모델에게 시킴) | 🆕 코드가 아는 말만 처리 |
| 도구 고르기 | 🟠 1회: 규칙 13개(3,586자) + 도구 17개(27,282자) | 🆕 Supervisor(코드 → 짧은 분류 호출) → 🟠 분야 Agent. 호출당 지금의 2~10% |
| 도구 모양 | 도구마다 칸 정의 반복 | ✏️ 분야마다 디스패처 `q` 하나, 칸 정의 한 번, 설명 대신 허용 값 목록 |
| 판단 위치 | 프롬프트 산문(대상 우선순위, 전체 상태, 준비 중, 법령 판단) | ✏️ 코드: targets.py(대상), 고정 계획, Supervisor |
| 안전망 | 1회 재시도 → 사과 | 🆕 pass → 일반 Agent 1회. 🆕 `AGENT_ORCH=off` |
| 출력 | 결과 2개 이상만 연결 요약 | ✏️ 결과 하나여도 코드 한 줄(순위 1위, 추이 최고·마지막) |
| 운영 | 요청마다 새 DB 연결, 질문 내내 쥠. 호출 상한 없음 | 🆕 연결 풀(조회 순간에만 빌림). 🆕 사용자별 분당·하루 상한 |

## 3. 예시: 복합 질문 하나

"가나에너지 1번 굴뚝 어제 초과했어? 초과면 보고해야 해?"

```mermaid
sequenceDiagram
  autonumber
  participant 화면
  participant 서버 as 서버(graph)
  participant SUP as Supervisor
  participant DA as 🟠 데이터 Agent
  participant LA as 🟠 법령 Agent
  participant DB as 🟢 RDS(풀)
  participant 법령 as 🟢 지식 기반
  화면->>서버: 질문 + 대화 id (❌ 화면 선택 없음)
  서버->>서버: 🆕 호출 상한 통과
  서버->>DB: 대화 기록 읽기 (연결을 빌렸다 바로 반납)
  서버->>서버: 🔵 가드 · 🛡️ 가드레일 · 🆕 고정 계획 해당 없음
  서버->>SUP: 🔵 '초과' → data, '해야' → law (모델 호출 없음)
  par 🆕 Send
    서버->>DA: 규칙 9줄 + q 하나
    DA-->>서버: q(tool=value, name=가나에너지 1번, period=yesterday, measure=max)
  and
    서버->>LA: 규칙 1줄 + search_law
    LA-->>서버: search_law(query=배출허용기준 초과 보고 의무)
  end
  서버->>서버: 🆕 q 풀기 → value(…) · ⚪ 호출 검사 통과
  서버->>DB: value 조회 (빌렸다 반납)
  서버->>법령: 검색 → 보고 관련 조문
  Note over 서버: 결과 2개 모두 정상 → 🟠 연결 요약 1회
  서버->>DB: 기록 저장 (트랜잭션 하나 동안만 빌림) · 🆕 orch={data,law · code}
  서버-->>화면: 요약 + 값 문장 + 법령 문장 + 표 + 통과한 단계
```

모델 호출은 Agent 2회 + 연결 요약 1회다. 12-03은 도구 고르기 1회 + 요약 1회였다. 대신 Agent 호출은 받는 글이 지금의 10% 이하이고, 두 Agent는 동시에 돈다.

## 4. 카드 길(`/agent/card`): 모델 없음, 큰 변화 없음

```mermaid
flowchart LR
  K1[대분류 4] --> K2[소분류 카드] --> K3["폼: 빈 칸만 입력<br/>(화면 선택은 폼 기본값으로만)"] --> PL["요청 계획 {card, args}"]
  PL --> RC["🟣 run_card<br/>칸 검사 → 같은 도구 실행"]
  RC --> NEW["🆕 판정 카드<br/>decision · alert_cause · forecast"]
  RC -->|법령 카드| LF{공통 내용?}
  LF -->|예| FX[고정 답]
  LF -->|아니오| SL["법령 검색<br/>🟠 요약 1회"]
  RC --> FU["⚪ 꼬리물기 카드<br/>🆕 판정 → 원인·추이·빈 값"]
  RC --> REC[🟢 대화 기록에 카드 턴 저장]
```

## 5. 대화 불러오기와 표 다시 보기 (spec 323 8절)

```mermaid
flowchart LR
  H[내 최근 대화 목록] -->|고름| GET["GET /conversations/{id}<br/>메시지 + 표 다시 보기 목록"]
  GET --> RES["🆕 POST /resume<br/>context_from_seq = 지금 · 직전 대상·본 순서 비움"]
  RES --> Q[이어서 질문]
  Q -.->|옛 턴은 모델 맥락에 없음| A2[/agent/ask/]
  GET -->|표 다시 보기 누름| RP["🆕 POST /replay<br/>답한 시각(now)으로 다시 실행"]
  RP --> NOTE[늦게 들어온 자료로 순서가 바뀌면 알림]
  RP --> ST["seen_tables에 추가 → 맥락 [다시 본 표 N]<br/>'그 표 2위'를 가리킬 수 있음"]
  ST -.-> A2
```

- 지금 열려 있는 대화는 불러오기 목록에서 고를 수 없다.
