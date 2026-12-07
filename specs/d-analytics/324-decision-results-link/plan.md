# Implementation Plan: AI 판정 결과를 에이전트와 대시보드에 연결

**Branch**: 사람이 이슈에서 만든다 | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: `specs/d-analytics/324-decision-results-link/spec.md`

## Summary

추론 흐름(019)이 운영 RDS `ml` 스키마에 남기는 판정·설명·실행을 읽어 다음 세 곳에 연결한다.

1. **에이전트 도구 2개**
   - `decision_status`(판정 상태 + 근거 후보, `view`로 나눔): 지금의 '준비 중' 틀을 채운다.
   - `forecast`(곧 넘을 곳): 새 도구다.
2. **카드 3장 사용 가능**: 판정 상태(새 카드), 경고 원인, 곧 넘을 곳.
3. **대시보드 읽기 라우트** `/api/decisions`: 굴뚝별 최신 판정.

조회만 하므로 모델 호출 수와 인프라는 바뀌지 않는다. 판정 이유와 피처 이름은 코드의 문구 표로 바꾸고, 모르는 이름은 그대로 보인다.

## Technical Context

- **Language/Version**: Python 3.11 (에이전트·대시보드 API 서버, 기존과 같음), TypeScript(웹의 카드 목록 복사본만)
- **Primary Dependencies**: FastAPI, psycopg(에이전트), 기존 도구 틀(`plan_call`·`queries`·`render`·`catalog`). 새 패키지 없음
- **Storage**: 운영 RDS PostgreSQL `ml.decision`·`ml.explanation`·`ml.run`(읽기만, 마이그레이션 009). 화면 키는 `ref.v_stack`
- **Testing**: pytest + 시험용 PostgreSQL(55433, 마이그레이션 전부 적용)에 가짜 판정 행. 웹은 vitest(카드 목록 동기화 시험)
- **Target Platform**: 기존 EC2 ASG의 에이전트·API 컨테이너(자동 배포)
- **Project Type**: 웹 서비스(서버) + 웹 화면의 카드 목록 복사본
- **Performance Goals**: 판정 질문 하나가 지금 DB 카드와 같은 수준(1초 안팎)
  - 최신 기준 시각 하나만 읽는다
  - 굴뚝 수(약 3천) × 2물질 = 수천 행 안에서 거른다
  - `decision_stack` 색인과 기본키(measured_at 앞)를 쓴다
- **Constraints**: 모델 호출 0 추가, 표 변경 0, 새 권한 0(`tms_app`은 `ml` SELECT 있음). 빈 칸은 0이 아니라 '없음'
- **Scale/Scope**: 도구 18개(17 + `forecast`), 카드 3장 사용 가능, 라우트 1개

## Constitution Check

| 원칙 | 판단 |
|---|---|
| I 수집 연속성 | 해당 없음. 원본·수집을 건드리지 않음 |
| II 비밀값 | 통과. 새 비밀 없음, 기존 IAM DB 인증 |
| III 코드로·적용은 사람 | 통과. 인프라 변경 없음, 배포는 PR 머지로 |
| IV 데이터 계약 우선 | 통과. 019 data-model §4(판정 표)와 C의 피처 이름을 그대로 읽음. 계약에 없는 칸을 쓰지 않음 |
| V 정직한 비교 | 통과. 확률은 '모델 추정(참고)', 단계는 규칙 버전과 함께. 성능 비교는 범위 밖(A 현황판) |
| VI 설명 가능한 결과 | 이 기능의 목적. 판정 이유, 규칙 버전, 모델 id, 기준 시각, 근거 후보를 보인다 |

비용: 새 리소스 없음. 질의는 기존 RDS에서 처리. Bedrock 호출 변화 없음.

## Project Structure

### Documentation (this feature)

```text
specs/d-analytics/324-decision-results-link/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── agent-tools.md       # decision_status·forecast 칸, 결과 표, 문장
│   └── decisions-api.md     # GET /api/decisions
└── tasks.md                 # /speckit-tasks
```

### Source Code

```text
services/dashboard-agent/
├── app/tools/queries_ml.py        # 새: 판정·설명·곧 넘을 곳 조회(바인딩 인자만)
├── app/tools/ml_labels.py         # 새: 판정 이유·피처 이름 → 문구, 단계 순서
├── app/tools/plan_call.py         # HANDLERS에 decision_status·forecast
├── app/tools/llm_schema.py        # decision_status 칸(scope·view) 확장, forecast 도구
├── app/tools/render.py            # 두 도구의 문장
├── app/chat.py                    # '준비 중' 분기 제거
├── app/prompt.py                  # 규칙 11 수정(판정 질문은 decision_status, 곧 넘을 곳은 forecast)
├── app/catalog/cards.json         # decision 카드 추가, alert_cause·forecast ready, 꼬리물기
└── tests/test_decisions.py        # 새
services/dashboard-api/
├── app/dashboard.py               # GET /api/decisions
└── tests/test_dashboard.py
smokestack-guard-web-v2/src/agent/cards/  # cards.json·card_plans.json 복사본 동기화(화면 변경 없음)
```

**Structure Decision**: 기존 에이전트 도구 틀에 도구 2개를 더한다(새 서비스 없음). 대시보드 API는 기존 `/api/day`와 같은 캐시 방식을 쓴다.

## Complexity Tracking

도구 수가 17에서 18로 는다. 경고 원인을 따로 도구로 두지 않고 `decision_status`의 `view=cause`로 합쳐 증가를 1개로 줄인다(research R2).
