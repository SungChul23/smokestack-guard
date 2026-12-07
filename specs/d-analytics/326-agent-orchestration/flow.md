# 에이전트 자유 입력 흐름 (2026-12-05 기준)

질문 한 개가 들어와 답과 기록이 남기까지의 순서다. 코드 기준: `services/dashboard-agent/app/` (`main.py` → `chat.py` → `orch/graph.py` → `tools/plan_call.py` → `tools/render.py` → `conversation_store.py`).

원칙: **모델은 뜻을 읽고 도구와 칸만 고른다. 숫자·문장은 코드가 만든다. 코드는 모델이 고른 도구를 바꾸지 않는다.**

색 구분: 코드 · 정규식 · Bedrock(모델 호출) · DB · 화면

## 1. 전체 흐름

```mermaid
flowchart TD
    classDef code fill:#e8f1ff,stroke:#3b6fd8,color:#0b2a66
    classDef rx fill:#fff4d6,stroke:#c58a00,color:#5a3d00
    classDef llm fill:#ffe3ea,stroke:#d0335a,color:#5c0a20
    classDef db fill:#e5f7ea,stroke:#2f9e57,color:#0d4022
    classDef ui fill:#f1e8ff,stroke:#7a4cc2,color:#2f1259
    classDef stop fill:#eeeeee,stroke:#777,color:#222

    U["화면: 자유 입력<br/>POST /agent/ask"]:::ui --> RL{"호출 상한<br/>사용자별 분당·하루<br/>ratelimit"}:::db
    RL -- 넘음 --> LIM["status=limited<br/>모델 안 부름"]:::stop
    RL -- 통과 --> OC["대화 열기<br/>open_conversation<br/>막힌 질문도 기록하려고 먼저"]:::db
    OC --> G1{"입력 가드<br/>guard.check_input<br/>욕설·SQL·프롬프트 빼내기·인사"}:::rx
    G1 -- 막음 --> REF["고정 거절 문장"]:::stop
    G1 -- 인사만 --> SM["고정 인사 문장"]:::stop
    G1 -- 통과 --> PII["개인정보 가림<br/>mask_pii"]:::rx
    PII --> G2{"AWS 가드레일 입력<br/>켜져 있을 때만"}:::llm
    G2 -- 차단 --> REF
    G2 -- 통과 --> JUNK{"뜻 있는 글자가 있나<br/>한글 음절·영문·숫자"}:::rx
    JUNK -- 없음 --> UNC["cannot unclear 고정 문장"]:::stop
    JUNK -- 있음 --> LC["이전 대화 불러오기<br/>가드를 모두 통과한 뒤에만<br/>load_context: 최근 10턴 · 직전 대상 · 본 순서 · 다시 본 표"]:::db
    LC --> CTX["맥락 만들기 D<br/>그림 4"]:::code
    CTX --> ORCH["오케스트레이션<br/>Supervisor → 분야 Agent<br/>그림 2"]:::llm
    ORCH --> FIX["호출 정리·검사<br/>그림 3"]:::code
    FIX --> RUN["도구 실행<br/>대상 고정 → SQL 조회<br/>그림 3"]:::db
    RUN --> MORE{"더 부를까<br/>이름 찾기 find 뒤에만 한 번 더<br/>그 밖은 정상·빈 결과·미지원·오류 모두 끝"}:::code
    MORE -- 한 번 더 --> ORCH
    MORE -- 끝 --> ANS["답 만들기<br/>그림 5"]:::code
    ANS --> OUT{"출력 검사<br/>프롬프트 유출 · 모델 글이면 가드레일 출력"}:::rx
    OUT --> SAVE["기록<br/>app.message · conversation.state<br/>활동 로그"]:::db
    SAVE --> RESP["화면: 답 · 표 · 꼬리 질문 카드<br/>통과한 단계(trace)"]:::ui
```

## 2. Supervisor와 분야 Agent (spec 326, LangGraph)

```mermaid
flowchart TD
    classDef code fill:#e8f1ff,stroke:#3b6fd8,color:#0b2a66
    classDef rx fill:#fff4d6,stroke:#c58a00,color:#5a3d00
    classDef llm fill:#ffe3ea,stroke:#d0335a,color:#5c0a20
    classDef stop fill:#eeeeee,stroke:#777,color:#222

    IN["질문 + 맥락 D"]:::code --> FP{"고정 계획?<br/>메시지 전체가 '지금 괜찮아?'류"}:::rx
    FP -- 예 --> FIXED["전국 초과·근접·미수신<br/>모델 호출 없음"]:::code
    FP -- 아니오 --> CR{"코드 분류 code_route<br/>영상·법령·판정·데이터 말<br/>이어지는 말 FOLLOW → 직전 분야"}:::rx
    CR -- 분야 정해짐 --> DOM["분야 목록<br/>최대 3"]:::code
    CR -- 모름 --> SUP["Supervisor 모델 분류<br/>입력: [직전] 분야·도구·대상<br/>+ [직전 질문] 원문 3개 + 질문<br/>도구: route d=data·decision·law·other·out"]:::llm
    SUP --> DOM
    SUP -- 확신 없음·other --> GEN["일반 Agent<br/>도구 전체"]:::llm
    SUP -- 호출 예외 --> DOWN["AI 응답 안내 MODEL_DOWN<br/>Bedrock 더 안 부름"]:::stop
    DOM -- out만 --> OUTS["cannot out_of_scope"]:::stop
    DOM -- video --> VID["cannot video<br/>K-TMS와 섞지 않음"]:::stop
    DOM --> PAR["분야 Agent 동시 호출<br/>LangGraph Send"]:::code
    PAR --> DA["데이터 Agent<br/>q 디스패처 · again · request_form<br/>cannot · last_basis · pass"]:::llm
    PAR --> DE["판정 Agent<br/>decision_status · forecast<br/>+ 같은 보조 도구"]:::llm
    PAR --> LA["법령 Agent<br/>search_law · pass"]:::llm
    DA --> MERGE{"모으기"}:::code
    DE --> MERGE
    LA --> MERGE
    MERGE -- 모두 pass --> UNC2["cannot unclear 고정 문장<br/>일반 Agent 안 부름"]:::stop
    MERGE -- 실제 조회가 있으면 --> DROP["다른 Agent의 폼은 버림"]:::code
    GEN --> NORM
    DROP --> NORM["정규화 normalize<br/>q → 도구 이름 · first_seen → last_ok view=first<br/>days N → date_from/to 또는 덮는 기간<br/>빠진 scope 채움 · date → period · 모르는 칸 버림"]:::code
    FIXED --> NORM
    NORM --> OUTC["호출 목록 → 그림 3"]:::code
```

- Agent는 모두 `toolChoice any`라 글로 답하지 않는다. 모델 글은 사용자에게 보이지 않는다.
- 규칙·도구 정의는 프롬프트 캐시(cachePoint)로 읽는다. 맥락 D는 질문마다 새로 보낸다.

## 3. 호출 정리 · 검사 · 실행

```mermaid
flowchart TD
    classDef code fill:#e8f1ff,stroke:#3b6fd8,color:#0b2a66
    classDef rx fill:#fff4d6,stroke:#c58a00,color:#5a3d00
    classDef llm fill:#ffe3ea,stroke:#d0335a,color:#5c0a20
    classDef db fill:#e5f7ea,stroke:#2f9e57,color:#0d4022
    classDef stop fill:#eeeeee,stroke:#777,color:#222

    C0["모델의 호출"]:::llm --> SPL{"특수 도구"}:::code
    SPL -- cannot --> CN["답 할 수 없음 사유 보관<br/>문장은 CANNOT_TEXT"]:::code
    SPL -- last_basis --> LB["직전 답의 기준 문장<br/>기록에서 물질·기간·시각"]:::code
    SPL -- again --> AG["직전 호출 + 바뀐 칸만<br/>filter는 더함 · 이름 바뀌면 직전 대상 id 버림"]:::code
    SPL -- 그 밖 --> FX
    AG --> FX["칸 정합성 fix_calls<br/>지역 있으면 범위=지역 · 굴뚝 번호 있으면 굴뚝 범위<br/>받지 않는 기간 칸 빼기 · 지어낸 이름은 사용자 말로 줄임<br/>도구는 바꾸지 않음"]:::code
    FX --> CF["거르기 지역 값 확인<br/>실제 지역·사업장 이름이 아니면 버림"]:::db
    CF --> CK{"형식 검사 check_calls<br/>없는 도구·칸·허용 값 · filter 안쪽 칸<br/>법령을 글로 답함 · 글로 되물음 · 쓸모없는 폼"}:::rx
    CK -- 문제 --> AP["사과 단답 APOLOGY<br/>모델 다시 안 부름"]:::stop
    CK -- 통과 --> RT{"도구 종류"}:::code
    RT -- request_form --> FORM["폼으로 묻기<br/>known은 미리 채움"]:::stop
    RT -- search_law --> LAW["법령 RAG (12-06)<br/>법령 Agent가 [문서 목록] 41개에서 문서 1~3개 고름<br/>→ 그 문서 안 검색(검색어 = 모델 말 + 사용자 질문 + 법령 용어 + 묻는 것)<br/>→ 근거 4조각으로 질문에 답하는 요약(첫 문장에 답, 장식 없음, 600토큰)<br/>→ 숫자·인용 확인 → 출처마다 국가법령정보센터 원문 링크"]:::llm
    RT -- 조회 도구 --> PIN{"대상 고정 targets.pin<br/>번호표 T1… · 기록에 보인 정식 이름<br/>→ 그 id 그대로"}:::code
    PIN -- 맞음 --> SQL
    PIN -- 짝 없음 --> RS{"이름 해석 resolve_scope<br/>'59번 굴뚝'·'굴뚝 3' 번호 떼기<br/>못 찾으면 끝 숫자를 굴뚝 번호로"}:::db
    RS -- 하나 --> SQL["조회 SQL<br/>RDS obs · ref · ml<br/>null은 0이 아니라 상태 번호"]:::db
    RS -- 여럿 --> PICK["후보 고르기 needs_input"]:::stop
    RS -- 없음 --> ERR["'찾지 못했습니다' 도구 안내<br/>모델 다시 안 부름"]:::stop
    SQL --> FL["목록 거르기 apply_filter<br/>ratio · rate · region · no_data"]:::code
    FL --> TH{"then 이어 보기?"}:::code
    TH -- 예 --> TN["목록 N위 대상으로 다음 도구<br/>모델 다시 안 부름"]:::db
    TH -- 아니오 --> RES["결과 ToolResult"]:::code
    TN --> RES
```

- 도구 호출은 질문당 최대 5회, 모델 시간 상한은 25초(`AGENT_TIME_BUDGET`). 모델은 보통 Supervisor 0~1회 + Agent 1회, 이름 찾기 뒤에만 1회 더.

### 탈출구: 틀림·예외·도구 없음·미지원은 Bedrock을 더 부르지 않고 단답 (2026-12-06)

| 상황 | 답 | 모델 다시 부름 |
|---|---|---|
| 입력 가드·가드레일에 막힘 | 고정 거절 문장 | 없음(맥락도 읽지 않음) |
| 뜻 있는 글자 없음 | 질문을 이해하지 못했습니다… | 없음 |
| Supervisor·Agent 호출 예외, 시간 상한 | 지금 AI 응답이 원활하지 않습니다… (받은 결과가 있으면 결과 + 여기까지만 확인했습니다) | 없음 |
| 모든 Agent가 pass(맡을 도구 없음) | 질문을 이해하지 못했습니다… | 없음(일반 Agent 안 부름) |
| 모델이 cannot | 이유별 한 문장(범위 밖·미지원·합계·욕설·영상) | 없음 |
| 형식 검사에 걸린 호출(없는 칸·값, 글로 답함, 쓸모없는 폼) | 죄송합니다. 이 질문은 처리하지 못했습니다. | 없음 |
| 도구 결과 오류(이름 못 찾음, 지원 안 하는 물질 등) | 도구의 고정 안내 | 없음 |
| 자료 없음·미지원 결과 | 도구의 고정 안내 | 없음 |
| 후보가 여럿 · 폼이 필요 | 후보 고르기 · 폼 | 없음 |
- 물질을 말하지 않은 호출은 NOx로 실행하고, 그 사실은 꼬리 질문으로 드러낸다(그림 5).

## 4. 맥락 D: 모델에게 보내는 글 (2026-12-05 채택)

운영 기록 83턴으로 A(지금)·B(길게)·C(대화 형식)·D를 비교해 D를 골랐다. 직전 질문은 원문 그대로가 가장 확실하고, 먼 턴은 이름과 흐름만 있으면 됐다.

```mermaid
flowchart LR
    classDef code fill:#e8f1ff,stroke:#3b6fd8,color:#0b2a66
    classDef db fill:#e5f7ea,stroke:#2f9e57,color:#0d4022
    classDef llm fill:#ffe3ea,stroke:#d0335a,color:#5c0a20

    ST["conversation.state<br/>직전 대상 · 본 순서 · 다시 본 표"]:::db --> H
    MSG["app.message 최근 10턴<br/>질문 · 실행 계획 · 결과 요약"]:::db --> H["맥락 만들기<br/>chat._context_block"]:::code
    H --> L1["[현재 시각] · [날짜표] · [즐겨찾기]"]:::code
    H --> L2["[직전 대상] · [본 대상 순서] · [다시 본 표]"]:::code
    H --> L3["[대상 번호] T1 정식 이름 / T2 … (직전)<br/>10턴에 나온 대상 전부, 최대 20<br/>모델은 name에 번호만 써도 됨"]:::code
    H --> L4["[앞선 흐름] 4~10턴 전<br/>한 줄: 질문 80자 → 도구 · 대상 · 기간 · 물질<br/>결과는 넣지 않음"]:::code
    H --> L5["[직전 대화] 직전 3턴<br/>질문 원문 500자 · 호출 칸 전부(대상은 이름)<br/>결과 1,500자"]:::code
    H --> L6["[질문] 이번 말"]:::code
    L1 & L2 & L3 & L4 & L5 & L6 --> AG["분야 Agent 입력"]:::llm
    MSG --> SUPL["Supervisor 입력<br/>[직전] 분야 · 도구 · 대상<br/>[직전 질문] 원문 3개 → 도구"]:::llm
```

| 방식 | 턴당 맥락 | 비교 결과(83턴) |
|---|---|---|
| A 지금(3턴, 300/700자 자름) | 1,100자 | 이어 받기를 몇 번 놓침 |
| B 길게(10턴 전부, 결과 1,500자) | 2,123자 | 가장 좋음 |
| C 대화 형식(10턴 메시지) | 2,006자 | 가장 나쁨(맥락을 놓침) |
| **D 채택** | **1,355자** | B와 같은 호출 57/83, 핵심 이어 받기는 B와 비슷 |

## 5. 답 만들기와 꼬리 질문

```mermaid
flowchart TD
    classDef code fill:#e8f1ff,stroke:#3b6fd8,color:#0b2a66
    classDef db fill:#e5f7ea,stroke:#2f9e57,color:#0d4022
    classDef ui fill:#f1e8ff,stroke:#7a4cc2,color:#2f1259

    R["결과들"]:::code --> RD["결과마다 render<br/>제목 한 줄 + 답 한 문장<br/>근거는 괄호 · 같은 시각은 적지 않음"]:::code
    RD --> T1["같은 제목이 이어지면 한 번만"]:::code
    T1 --> T2["기준 시각 줄이 모두 같으면 끝에 한 번<br/>'… 측정분 기준'"]:::code
    T2 --> ST{"상태"}:::code
    ST -- 폼 --> F["폼 안내 + 미리 채운 칸"]:::ui
    ST -- 후보 --> P["후보 고르기"]:::ui
    ST -- 답할 수 없음 --> C["고정 문장 + 가장 가까운 카드"]:::ui
    ST -- 정상 --> NX{"꼬리 질문 1장"}:::code
    NX -- 물질을 말하지 않음 --> SX["같은 조건으로 SOx 보기<br/>'물질을 말하지 않아 NOx로 답했습니다'"]:::ui
    NX -- 그 밖 --> CAT["카드 규칙표 next<br/>catalog.pick_next"]:::db
    SX --> OUT["답 · 표 · 카드"]:::ui
    CAT --> OUT
```

- 맨 위 연결 요약(compose)과 끝의 '질문에 없던 값은 …로 봤습니다' 줄은 없앴다(2026-12-05).

## 6. 예: 이어지는 질문 "중앙값은?"

```mermaid
sequenceDiagram
    autonumber
    participant UI as 화면
    participant M as main.py
    participant C as chat.py
    participant S as Supervisor
    participant A as 데이터 Agent
    participant DB as RDS

    UI->>M: "다라화학 1번 어제 NOx 평균"
    M->>C: 질문 + 맥락(직전 없음)
    C->>S: 코드 분류: 데이터 말
    S->>A: 맥락 D + 질문
    A-->>C: q(tool=value, name=다라화학 1번, period=yesterday, measure=mean, pollutant=nox)
    C->>DB: 이름 해석 → S2:1 · 평균 조회
    C-->>UI: 다라화학㈜ 굴뚝 1 / NOx의 어제 평균은 … 입니다. / … 측정분 기준
    UI->>M: "중앙값은?"
    M->>C: 질문 + 맥락([직전 대화]에 직전 호출, [대상 번호] T1 다라화학㈜ 굴뚝 1 (직전))
    C->>S: 코드 분류: 이어지는 말 → 직전 분야(데이터)
    S->>A: 맥락 D + 질문
    A-->>C: again(set: measure=median)
    C->>C: 직전 호출 + measure=median (대상 id S2:1 그대로)
    C->>DB: 중앙값 조회
    C-->>UI: NOx의 어제 중앙값은 … 입니다.
```
