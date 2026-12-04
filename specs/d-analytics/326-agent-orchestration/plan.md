# Implementation Plan: 에이전트 오케스트레이션 1단계(위임형)

**Spec**: [spec.md](spec.md) | **Date**: 2026-12-04 | **담당**: D

## Summary

자유 입력 처리를 그래프로 나눈다: 고정 계획(코드) → Supervisor → 전문 Agent(데이터·판정·법령, 안전망은 일반) → 기존 실행·답 작성·저장.
전문 Agent마다 도구를 디스패처 하나(`q`)로 보여서, 반복되던 칸 정의를 없앤다. 호출당 규칙과 도구 정의를 지금의 10% 이하로 줄인다(시제품 실측 1.1~7.9%).

## Technical Context

- **언어/버전**: Python 3.11 (서버 이미지 `python:3.11-slim`)
- **주요 의존성**: FastAPI, boto3(Bedrock Converse), psycopg. **추가는 `langgraph`**(StateGraph·Send만, LangChain 모델 래퍼는 쓰지 않음)
- **저장소**: RDS PostgreSQL `app.*`. 표 변경과 마이그레이션은 없다
- **시험**: pytest, 시험용 DB 컨테이너(55433), 로컬 다리(`BridgeClient`), 불변 조건·시나리오 시험
- **제약**:
  - Bedrock 호출을 하는 시험은 동의 후에만 한다
  - 카드 경로는 바꾸지 않는다
  - 발표(12-17) 전에 끝낸다
  - 되돌리기 스위치 `AGENT_ORCH`
- **규모**: 질문당 모델 호출은 0~4회다. 분류 0~1회, Agent 1~3회, 넘기기 0~1회이고, 연결 요약은 지금과 같다

## Constitution Check

| 원칙 | 판단 |
|---|---|
| 수집 공백을 만들지 않는다 | 해당 없음(수집 코드 변경 없음) |
| 비밀값 | 새 비밀 없음. 모델 id와 가드레일 설정은 지금 경로 그대로 |
| 정본은 S3, RDS는 복사본 | 해당 없음(읽기만) |
| 최종 판정은 규칙 엔진·ML | 지킨다. 판정 Agent는 `ml.decision`을 읽기만 한다 |
| 비용 고지 | 질문당 $0.003~$0.012(추정)를 spec에 적었다. 실측은 동의 후 1회 |

통과. 위반 없음.

## Project Structure

```
services/dashboard-agent/app/
├── orch/                    # 새로 만듦
│   ├── graph.py             # StateGraph: guard → fixed → supervisor → Send(agent) → execute → report → save
│   ├── fixed.py             # 고정 계획(전체 상태 조합, 준비 중, 범위 밖, 변경 요청). 아는 말만
│   ├── route.py             # Supervisor: 코드 분류 표 + 모델 분류(route 도구) + 안전망
│   ├── agents.py            # 분야별 규칙·도구 묶음(contracts/agent-prompts.md 그대로), q 풀기, pass 처리
│   └── prompts.py           # 규칙 글(분야별 몇 줄), 공통 허용 값 목록
├── chat.py                  # ask(): AGENT_ORCH=on이면 graph로, off면 지금 경로. 실행·답 작성 함수는 graph가 다시 씀
├── tools/llm_schema.py      # build_tools()는 그대로(옛 경로·일반 Agent 스냅숏). 디스패처 생성 함수 추가
└── conversation_store.py    # evidence.orch, state.last_domain 저장·불러오기 때 지우기
services/dashboard-agent/scripts/prompt_size.py   # Agent별 글자 수 측정
services/dashboard-agent/tests/
├── test_orch_route.py · test_orch_dispatch.py · test_orch_fallback.py · test_orch_prompts.py(길이 10% 이하, 스냅숏)
└── test_invariants.py · test_scenarios_bridge.py (오케스트레이션 경로에서도 돌게 확장)
```

## 단계

1. **디스패처와 축약 정의**: `agents.py`와 `prompts.py`를 만든다. 길이 시험과 `q` 풀기 시험을 붙인다. 모델 경로는 아직 그대로다.
2. **고정 계획과 Supervisor 코드 분류**: 분류 표 시험을 붙인다.
3. **그래프 조립**: `graph.py`를 만든다. `chat.ask`에서 스위치로 분기하고, 실행·답 작성·저장은 기존 함수를 다시 쓴다.
4. **기록**: `evidence.orch`, `state.last_domain`, 질의 기록의 `stage`를 남긴다.
5. **시험**: 기존 시험, 불변 조건, 로컬 다리 시나리오(기존 16개 + 새 8개)를 돌린다. 위반 0이 나올 때까지 고친다.
5-1. **12-04 보강**(research 11 R1~R4): 한 번 더 고르기, 핵심 설명, 풀기 규칙, 섞인 질문 분류 시험.
6. **실제 Haiku 1회**: 동의를 받은 뒤에 잰다. 27/33 미만이면 그 문항의 Agent 규칙 한 줄씩을 보강한다. 다시 잴 때는 다시 묻는다.

## 위험과 대응

| 위험 | 대응 |
|---|---|
| 짧은 정의 때문에 Haiku가 칸을 잘못 채움 | 서버 검사가 한 번 다시 시킨다(지금과 같음). 실측에서 많으면 그 칸만 짧은 설명을 되살린다 |
| Supervisor가 잘못 분류 | 넘기기(pass)로 일반 Agent에 보낸다. 기록의 `by`와 `passed`로 비율을 본다 |
| 섞인 질문에서 호출 수 증가 | Agent는 최대 3개, 넘기기는 1회까지 |
| 발표 직전 문제 | `AGENT_ORCH=off`로 지금 경로로 되돌린다 |
| 로컬 다리는 Haiku가 아님 | 흐름만 다리로 확인하고, 정확도는 실측 1회로 확인한다 |
