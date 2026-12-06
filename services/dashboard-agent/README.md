# dashboard-agent

에이전트 서버(LangChain + Bedrock). 지금은 배포 길을 확인하는 최소 앱이고, D·E가 이 폴더에서 이어서 개발한다.

- 실행 환경 약속(포트, `/health`, `/agent/` 접두사, 환경 변수): [contracts/app-runtime.md](../../specs/a-platform/009-service-infra/contracts/app-runtime.md)
- 배포: 이 폴더가 바뀐 커밋이 main에 머지되면 `.github/workflows/dashboard-agent.yml`이 이미지를 만들어 켜진 서버에 배포한다. PR에서는 테스트·빌드만 한다.

## 로컬

```bash
pip install -e ".[dev]"
ruff check . && pytest -q
uvicorn app.main:app --reload --port 8000
```

## 로그인·자격 (013)

| 라우트 종류 | 붙이는 것 | 예 |
|---|---|---|
| 공개 | 없음 | `/health` |
| 로그인만 | `user: LoggedInUser` | `/api/me`, `/api/invite` |
| **기본** | `user: CurrentUser` (로그인 + 그룹 `members`) | 그 밖의 모든 라우트 |

자격이 없으면 `403 {"detail": {"code": "not_member", …}}`. 로컬 개발은 `AUTH_DISABLED=1`(로그인·자격 모두 건너뜀, 운영 서버에는 넣지 않음).
약속: `specs/a-platform/013-google-login-invite/contracts/auth-api.md`

## 질문 처리 (spec 317·320 이후 새 구조)

옛 정규식 중심 구조(#67)는 닫고, **카드 → 조회 도구 → LLM 도구 호출**로 다시 만들었다.

```
입력 → app/guard.py(정규식) → app/guardrail.py(AWS 가드레일, 켜면) → 모델이 도구·칸 선택(app/chat.py)
     → 코드 검사(app/tools/guards.py) → 도구 실행(app/tools/plan_call.py) → 출력 검사 → (가드레일 출력) → 화면
```

| 경로 | 쓰임 |
|---|---|
| `POST /agent/ask` | 자유 입력. 가드 → 모델이 도구 선택 → 실행. 응답의 `trace.steps`가 입력·가드·모델·검사·도구·출력 단계(화면 "입력 → 흐름 → 출력"에 그대로 보임) |
| `POST /agent/card` | 카드 폼이 만든 요청 계획(모델 없음) |

- **대상은 사용자가 말한 이름 > 직전 대화('아까·그 굴뚝') > 내 즐겨찾기로만 정한다.** 지도에서 무엇을 골랐는지는 판단에 쓰지 않는다(모델이 선택·직전 대화·이름을 저울질하다 생기는 오류가 컸다). 이름도 직전 대화의 대상도 없이 '이 굴뚝'이라고만 하면 폼으로 묻는다. 서버는 요청의 `context.selectedTarget`을 받아도 무시한다.
- 숫자와 표는 도구 결과를 코드(`app/tools/render.py`)가 문장으로 만든다. 모델 글은 도구 없이 거절·안내할 때만 보인다.
- 되물을 일은 폼으로: 응답 `form`(카드와 미리 채운 칸) → 화면이 카드 폼을 채워 연다. 이름이 모호하면 `pick`(후보 선택).
- 코드 검사: 스키마·범위, 기본값 있는 칸을 묻는 폼, 법령 질문에 도구 없이 글로 답함, 글로 되묻기, 시스템 프롬프트 유출. 걸리면 이유를 알려 1회 다시 시키고 그래도 안 되면 사과.
- 도구 호출 5회에서 자르고 같은 호출을 되풀이하지 않는다. 시스템 프롬프트·도구 목록은 프롬프트 캐시를 쓴다.
- 법령 검색(`search_law`): A의 지식 기반(`tms-rag-docs`, Titan Text Embeddings V2 + OpenSearch, `Retrieve` HYBRID)에서 **현행 문서만** 찾는다(구판 업무편람 제외). 요약은 찾은 조각만 근거로 쓰고 숫자·인용 번호를 코드가 확인하며 출처 줄은 코드가 붙인다(`app/docs_search.py`, `app/rag_query.py`는 A의 `services/rag-docs/rag_query.py` 복사본). 지식 기반에 닿지 않으면 요청만 기록한다.
- 정확도 측정 결과: `specs/d-analytics/321-agent-card-tool-loop/spec.md`의 '측정'. 평가 도구·생성 문항은 2026-12-03부터 저장소에 두지 않는다(로컬 전용). 이후 개선은 운영 사용 기록(질의 기록·반응 신호, spec 323)으로 한다. 가드 시험의 정상 질문·공격 문장 목록(`scripts/eval_toolcall/cases.py`·`cases_extra.py`)만 남긴다(`tests/test_guard.py`가 읽는다)

### 질문 기록 (`agent_ask`)

질문 한 건마다 한 줄 JSON(`log_type: activity`)이 서버 표준 출력으로 나가고, CloudWatch `/tms/app/agent` → A의 로그 라우터 → OpenSearch `activity-*`(Dashboards)로 간다. 막힌 질문·오류도 남는다. 대화 내역 저장(DB)과는 별개다.

| 항목 | 내용 |
|---|---|
| 누가·언제 | `sub`(Cognito), `user`(Cognito 사용자 이름), `ts`(서울 시각), `request_id` |
| 질문 | `question` — 개인정보를 가린 문장(500자까지) |
| Bedrock이 한 일 | `bedrock.out[]` — 호출마다 고른 도구·칸과 모델이 쓴 글, `bedrock.calls`·토큰(입력·캐시 읽기·출력, 법령 요약 포함) |
| 실행·답 | `plan`(실행한 카드와 칸), `tools[]`(도구·상태·행 수·앞 5행 요약), `answer`(최종 답, 1500자까지), `answer_by`(`code` 도구 결과로 코드가 만듦 · `model` 모델 글 · `rag` 법령 요약 · `fixed` 고정 문장) |
| 상태 | `status`(ok·blocked·smalltalk·form·needs_input·refused·apology·error), `blocked_by`(예: `regex:prompt_extraction`), `steps[]`(흐름 단계 요약), `ms` |

- 개인정보(주민번호·카드·전화·이메일)는 질문·답·모델 글에서 가린다. 원문과 결과 표 전체는 남기지 않는다.
- 숫자와 표는 DB에서 오고(`answer_by=code`) Bedrock이 쓰는 것은 도구 선택과 거절·안내·법령 요약뿐이다.
- 기록이 실패해도 답은 막지 않는다. 보관: CloudWatch 14일, activity 인덱스 28일(A의 설정).

### 환경 변수

| 이름 | 쓰임 |
|---|---|
| `AGENT_MODEL_ID` | 모델(기본 `global.anthropic.claude-haiku-4-5-20251001-v1:0`). 평가는 이 모델로 했다 |
| `GUARDRAIL_ENABLED` | 기본 자동: SSM `/tms/app/config/guardrail-*`를 읽을 수 있으면 AWS 가드레일(2차)을 켠다(운영 서버는 설정 없이 켜지고, 권한 없는 PC는 꺼진 채 계속). `0` 끔, `1` 강제. ID·버전·차단 목록은 SSM에서 읽는다(spec 017) |
| `DOCS_SEARCH_ENABLED` | 기본 자동: SSM `/tms/app/config/rag-knowledge-base-id`를 읽고 `Retrieve`가 되면 법령 검색을 켠다(운영 서버는 자동, 권한 없는 PC는 꺼진 채 계속). `0` 끔, `1` 강제. 요약 모델은 `RAG_MODEL`(기본 Haiku 4.5) |
| `AUTH_DISABLED=1` | 로컬 개발 전용(로그인 검사 건너뜀). 운영 서버에는 넣지 않는다 |
| `DB_POOL_MIN`·`DB_POOL_MAX`·`DB_POOL_TIMEOUT` | 연결 풀(기본 1·5·8초, 2026-12-04). 요청은 조회 한 번·트랜잭션 하나 동안만 연결을 빌린다. 그래서 모델을 기다리는 동안에는 연결을 쥐지 않는다. IAM 토큰은 새 연결을 만들 때만 받는다. 대시보드 API도 같은 변수로 풀을 쓴다(요청 동안 하나) |
| `AGENT_ORCH` | 자유 입력을 오케스트레이션으로 처리한다(spec 326, **기본 켜짐**): 고정 계획 → Supervisor → 분야 Agent(데이터·판정·법령, 안전망 일반). `0`이면 12-03 단일 경로(도구 17개 + 규칙 13개)로 되돌린다 |
| `AGENT_SPLIT` | 오케스트레이션 안에서 분야를 나누는가(기본 켜짐: Supervisor + 데이터·판정·법령 Agent). `0`이면 하나짜리 Agent가 데이터·판정·법령 도구를 함께 본다(Supervisor 없음). 둘 다 검사·실행·답 작성은 같다. 구조는 측정 비교 중(12-06) |
| `AGENT_RATE_PER_MIN`·`AGENT_RATE_PER_DAY` | 자유 입력 사용자별 상한(기본 10·200, `0`이면 끔). 넘으면 모델을 부르지 않고 `status=limited` 안내로 답한다. 하루 상한은 질의 기록(`app.query_log`, KST 오늘)으로 세서 서버가 여러 대여도 맞다. 분당 상한은 서버마다 센다. 카드와 로컬 사용자는 세지 않는다 |
| `AGENT_FIXED_NOW` | 로컬 시험 전용: 보관 자료로 확인할 때 '지금'을 고정(`YYYY-MM-DDTHH:MM`, KST) |
| `AGENT_CONVERSATION_STORE` | 대화 기록 저장(spec 323). 기본 켜짐(운영 로그인에서만 저장). `0`이면 끄고 예전처럼 화면이 보낸 직전 3턴으로 동작한다(문제 시 즉시 되돌리기). `AUTH_DISABLED=1`(로컬)은 항상 저장하지 않는다 |
| `AGENT_COMPOSE` | 연결 요약(spec 321 FR-11). 기본 켜짐: 여러 도구 결과가 모두 정상이면 모델이 맨 위 1~3문장을 쓰고 코드가 검사한다(탈락하면 코드 틀 한 줄). `0`이면 모델을 부르지 않고 코드 틀 한 줄만 붙인다 |
| `AGENT_TIME_BUDGET` | 질문 하나의 모델 호출 시간 상한(초, 기본 25). 넘으면 새 모델 호출을 하지 않고 받은 결과 + 사과로 답한다. 모델 호출이 실패하면(요청 한도·시간 초과·권한) 500 대신 안내 문장(`status=unavailable`) 또는 부분 답(`partial`). Bedrock 클라이언트는 응답 대기 15초·adaptive 재시도 1회 |
| `AGENT_COMPOSE_TIMEOUT` | 연결 요약 시간 상한(초, 기본 4). 넘기면 기다리지 않고 코드 틀 한 줄로 답한다 |

### 로컬에서 사람이 시험하기

```bash
# 1) 로컬 DB(보관 자료 적재는 scripts/seed_local.py) — 도커 pgvector가 55432에 떠 있어야 한다
# 2) 서버 (Bedrock은 본인 AWS 자격으로 부른다)
AUTH_DISABLED=1 DB_HOST=localhost DB_PORT=55432 DB_NAME=tms_local DB_USER=postgres DB_PASSWORD=<로컬 비밀번호> \
DB_SSLMODE=disable AGENT_FIXED_NOW=2026-11-12T23:30 uvicorn app.main:app --port 8010
# 3) 화면: services/dashboard-web/.env.local 에 VITE_CARD_URL=http://127.0.0.1:8010, VITE_DEV_LOGIN=1 → npm run dev (5173)
```

### 올리기 전 점검 (A·D)

- [x] 서버 역할이 Bedrock 모델을 부를 수 있다(`bedrock:InvokeModel`, `infra/stacks/tms-app/iam.tf`). 가드레일은 서버가 SSM을 읽을 수 있으면 자동으로 켜진다(서버 환경 변수 추가 불필요, 처음에는 감지만).
- [x] 로컬(D PC)에서도 가드레일을 시험할 수 있다(`ApplyGuardrail`·SSM `guardrail-*` 읽기 권한 부여됨). 권한이 없는 PC는 1차 가드만으로 계속한다.
- [ ] 가드레일은 처음 `guardrail-enforce=none`(모두 감지만)이다. 운영 기록(Dashboards "에이전트 가드")을 본 뒤 정책별로 차단을 켠다. `tamper_request`는 흔한 질문(`초과한 굴뚝`)도 감지하므로 차단에 쓰지 않는다.
- [x] 로컬에서도 법령 검색이 된다(개발자 IAM에 `bedrock:Retrieve` 부여됨). 실제 검색 질문 2개로 확인했다(현행 문서만 인용, 출처 줄 정확). 법령 답은 약 6초(검색 3초 + 요약·근거 확인).
- [ ] 대화 내역 저장(spec 323): 아래 "대화 기록" 절의 운영 적용 순서(마이그레이션 301·302 → 서버 → 화면)를 사람이 실행한다.
- `app/guard_result.py`는 A의 `services/agent-guard/guard_result.py`를 고치지 않고 복사한 것이다(규칙이 바뀌면 A가 알리고 다시 복사).

## 대화 기록 (spec 323, 운영 로그인에서만)

운영(로그인)에서는 질문·답을 RDS `app.conversation`·`app.message`·`app.query_log`에 **요약 기록**으로 남기고, 모델 맥락의 직전 대화를 **서버 기록으로만** 만든다(화면이 보낸 글은 쓰지 않는다). 형식: `specs/d-analytics/323-agent-conversation-state/contracts/conversation-record.md`.

- 한 턴 = 질문 행(가린 원문, 화면 선택) + 답 행(코드가 만든 답 문장 + 근거: 실행 계획·실제 대상 id·결과 상태·보여 준 대상 상위 10·폼·후보·꼬리물기). 결과 표 전체는 남기지 않는다. 카드·후보 선택(`/agent/card`, `source=pick`)도 같은 형식으로 남긴다.
- 대화 상태: 직전 대상·기간·물질, 앞서 본 대상(최대 5). 모델 맥락에 `[직전 대상]`·`[앞서 본 대상]` 줄로 준다. 대화 제목(첫 질문 60자)은 후속 '내 최근 대화' 목록용.
- 대화는 언제나 "대화 id + Cognito sub"로 찾는다. 남의 것·없는 것이면 조용히 새 대화. 대화 id는 서버가 만든다.
- 저장·읽기가 실패해도 답은 그대로 나가고, 흐름 단계에 "대화 기록" 줄이 남는다.
- 로컬(`AUTH_DISABLED=1`)·스위치 꺼짐(`AGENT_CONVERSATION_STORE=0`)은 저장하지 않고 예전처럼 동작한다(로컬 브릿지 시험·평가 도구 그대로).
- 화면은 탭 보관소(sessionStorage `moki.chat.v1`)에 대화 id와 말풍선(최근 40개, 큰 시계열 제외)을 둬서 같은 탭 새로고침에 이어진다. 사용자가 바뀌거나 로그아웃·"새 대화"면 비운다.
- 보존 1달. 정리 SQL은 data-model.md에 있고 실행 방식은 2026-12-17 발표 뒤 정한다.

**운영 적용 순서(사람이 실행)**
1. `services/dashboard-load`에서 `python run_dashboard_load.py migrate --dry-run` → 301(대화 상태 칸)·302(보고 뷰·`tms_report` 역할)만 새로 적용되는지 확인 → `migrate`(베스천 터널, `tms_admin`)
2. 에이전트 서버 배포(환경 변수 추가 불필요, 기본 켜짐). 문제가 있으면 `AGENT_CONVERSATION_STORE=0`으로 되돌린다
3. 화면 배포 → 로그인 후 두 턴 → 새로고침 → 이어지는지, `SELECT count(*) FROM app.message`가 늘어나는지 확인
4. 운영에서 질문으로 확인하면 Bedrock 요금이 생긴다(질문 수 × 단가를 먼저 알리고 동의를 받는다)

## 지금 연결부만 있는 것과 보류한 것 (2026-11-27 결정)

- **판정 상태(`decision_status`)는 연결부만 있다.** E의 판정 결과(Decision History: 정상·주의·경고·경고 후보·초과·판단 보류와 판정 근거)가 연결되기 전까지는 "왜 경고 상태야?"·"경고 단계야 주의 단계야?"를 부르면 고정 문장으로 "아직 준비 중"이라고 답하고 모델을 다시 부르지 않는다(`app/chat.py` `DECISION_NOT_READY`). 결과가 생기면 이 도구가 조회하도록 채운다. 칸은 굴뚝·사업장 이름과 물질뿐이다.
- **결과 캐시(같은 질문·같은 데이터 시각이면 답을 다시 만들지 않는 방식)는 만들지 않았다.** 사용자가 아직 적으므로 실제 질문 기록(`agent_ask`)에서 중복률과 질의 시간을 본 뒤에 정한다. 캐시를 만든다면 굴뚝·물질·기간·최신 측정 시각·즐겨찾기 여부를 키로 해야 한다(30분마다 갱신되는 실시간 값을 무조건 캐시하지 않는다).
- **문서 검색 품질 평가는 로컬 `scripts/kb_eval/`(저장소에 두지 않음)** 에서 했다. 질문 CSV(`questions.csv`, 126개)를 지식 기반에 `Retrieve`만으로 검색해 정답 문서·키워드가 몇 위에 나오는지 세고, 저장한 결과로 재순위 같은 후처리를 호출 없이 시험한다. 서울 리전에는 재순위화(rerank) 모델이 없다(도쿄에만 있음, 2026-11-27 확인).


## 카드 경로 (`POST /agent/card`, 모델이 도구를 고르지 않는다)
- 화면의 카드 폼이 만든 요청 계획(`{card, args}`)을 그대로 실행한다. 카드 이름이 도구 이름과 같으면 그 도구를, 아래는 예외다.
  - **법령 카드 7개**(`limits`·`penalty`·`devices`·`center_rule`·`law_text`·`term`·`law_faq`): 폼 값을 검색어·질문 문장으로 바꿔 문서 검색(`search_law`와 같은 길)으로 답한다. 요약에만 모델(Haiku)이 쓰여 카드 한 번에 약 1.3~1.5¢가 든다(추정). 지식 기반이 꺼져 있으면 "연결되지 않았습니다"라고 답한다. (`app/tools/law_cards.py`)
  - **`when`(시점 찾기)**: 가장 높았던 시각은 `value`의 `peak_time`으로 답하고, "값이 높아지기 시작한 시각"은 아직 도구가 없어 안내만 한다.
  - **`site_info`(사업장 정보)**: 지역·주소·굴뚝 수·굴뚝별 허용기준(자료에 실린 가장 최근 값). 자유 입력에서는 모델도 부를 수 있는 도구다.
  - **카드 경로 전용 6개**(`app/tools/plan_call.py` `CARD_ONLY`): 모델이 고르는 도구 목록에는 넣지 않았다(넣으면 캐시된 프롬프트와 도구 선택 정확도가 바뀌어 평가를 다시 해야 한다). 자유 입력에 열 때는 평가 후 `HANDLERS`로 옮긴다.
    - `signal`·`favorites`·`region_view`: 굴뚝을 초과(100% 이상)·근접(90% 이상)·정상·자료 없음으로 세고 정상이 아닌 굴뚝을 보여 준다. `latest`는 가장 최근 정상 값, 그 밖의 기간은 기간 중 최대 비율로 가른다. 즐겨찾기·지역 카드는 범위를 받지 않고 각자 정한다.
    - `exceed_history`: 굴뚝별 초과 횟수(이어진 칸은 1번)·넘은 칸 수·넘은 날 수. `exceed_duration`: 굴뚝 하나의 초과 구간별 지속 시간(칸 수 × 30분).
    - `excluded`: 상태 코드로 계산에서 빠진 칸을 이유별로 센다(굴뚝 하나 또는 사업장). 행이 아예 없는 칸은 `gaps`의 일이다.
    - `compare`: 굴뚝 하나의 두 기간(A·B) 또는 두 굴뚝의 같은 기간을 평균·최댓값·최솟값으로 나란히 보이고 차이(B − A)를 계산한다. 두 번째 굴뚝 이름이 하나로 정해지지 않으면 후보를 안내한다.
    - `overnight`: 기준 시점(어제 저녁 6시·오늘 0시·최근 6시간) 이후 새로 초과한 곳, 기준 아래로 내려온 곳, 정상 수신이 끊긴 곳. 시작 직전 24시간의 마지막 정상 값과 비교한다.
    - `region_compare`: 같은 시·군·구(사업장이 3곳 미만이면 시·도)에서 기준 대비 평균의 위치. 순서는 위치일 뿐 좋고 나쁨을 단정하지 않는다.
    - `device_suspect`: 같은 값이 6시간 이상 이어짐·0이 이어짐·상태 코드로 빠진 칸 증가·기준 200% 초과 극단값을 점검해 "확인할 단서"만 보인다. 측정기 이상을 판정하지 않는다. (`app/tools/queries_more.py`)
    - **리포트 3개**(`app/tools/report.py`, spec 322): `report`(운영 요약 리포트: 개요·수신 현황·최고값과 시각·기준 초과·결측 Top·직전 기간 대비), `month_card`(굴뚝별 초과 횟수·최고값·수신률을 직전 기간과 나란히), `complaint`(사업장의 굴뚝별 값·허용기준·자료 상태·출처 시각). 숫자·문장은 코드가 만들고 모델은 쓰지 않는다. 종류가 기간을 정한다: 일일=어제, 오늘=진행 중, 주간=지난 7일, 월간=이번 달 1일~마지막 수신, 지난달=지난달 전체. 초과는 허용기준 100%, 한 번에 굴뚝 40곳까지다. 표는 굴뚝별 한 줄의 넓은 표이며 CSV도 같은 열이다(머리행 없음). 판정·경고 원인 문구는 만들지 않는다. 범위가 굴뚝 하나면 '몇 곳·가장 많은 곳' 같은 여러 굴뚝용 말 없이 굴뚝 하나용 문장으로 쓴다. 최고값이 여러 칸에서 같으면 가장 이른 시각과 그 칸 수를 적는다.
    - **기간**(`app/tools/report_range.py`): 특정 날짜·기간 지정(최대 92일). 전국·지역·즐겨찾기는 일일 스냅샷을 날짜별로 합치고(없는 날·오늘은 원자료로 메움), 굴뚝 하나·사업장 하나만 시작·끝 시각(30분 단위)을 조정한다. 전국 일일 스냅샷은 `app/tools/report_snapshot.py`와 배치 `python -m app.jobs.daily_report`.
- 화면 카탈로그(`dashboard-web/src/agent/cards/catalog.ts`)에서 `ready`인 카드는 서버가 실제로 실행할 수 있어야 한다. `tests/test_law_cards.py`가 두 곳의 카드 이름을 서로 맞춰 본다(카드를 추가·수정하면 둘을 같이 고친다).
