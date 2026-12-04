# Tasks: spec 326 에이전트 오케스트레이션 1단계

- [X] T001 축약 규칙·디스패처 도구(`app/orch/prompts.py`), 허용 값은 llm_schema·카탈로그에서 가져옴
- [X] T002 고정 계획·코드 분류(`app/orch/route.py`)
- [X] T003 Orchestrator(`app/orch/graph.py`): 분류 호출·안전망·StateGraph+Send 동시 호출·넘기기·결과 이어 주기·칸 채우기(R3)
- [X] T004 `chat._ask` 연결(도구 고르기 한 곳), 한 번 더 고르기(R1), 유출 검사에 Agent 규칙 포함, 기본 켜짐(`AGENT_ORCH=0`이면 단일 경로)
- [X] T005 기록: `evidence.orch`, `state.last_domain`(불러오기 때 지움), 질의 기록 `tool_choice.stage`
- [X] T006 `pyproject.toml`: langgraph, 패키지 `app.orch`. 도커 이미지 빌드·불러오기 확인
- [X] T007 `tests/test_orch.py` 26개, 전체 시험, 불변 조건(두 경로 300×20)
- [X] T008 문서: contracts(코드에서 뽑음), architecture, quickstart, README 환경 변수
- [X] T009 실제 모델 측정 SC-007: 13/15, 질문당 $0.0051·1.4회·중앙 1.8초(research 11). 남은 2개는 toolChoice any·설명 보강으로 조치(조치 뒤 재측정은 선택)
- [ ] T010 로컬 다리 시나리오(오케스트레이션 켬)
