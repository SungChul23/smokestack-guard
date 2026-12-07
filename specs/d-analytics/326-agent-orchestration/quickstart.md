# Quickstart: spec 326 확인 (Bedrock 호출 없음)

모든 확인은 로컬 다리(모델 대신 Claude 하위 에이전트가 답함)와 시험용 DB로 한다. 실제 Haiku 측정은 마지막에 동의를 받아 1회만 한다.

## 1. 길이와 동작 (모델 없음)

```
TEST_PG_PASSWORD=probe TEST_PG_PORT=55433 pytest tests/ --basetemp <scratchpad>/pt
```
- 기존 시험이 모두 통과한다. 운영 기본은 오케스트레이션이지만, 단일 경로의 단계·응답 순서를 보는 기존 시험은 conftest가 `AGENT_ORCH=0`으로 돌린다.
- `tests/test_orch.py`(26개)가 오케스트레이션을 켜고 확인하는 것:
  - 코드 분류 표, 고정 계획, 호출마다의 길이(10% 안팎)
  - 칸 채우기(scope·period=date·R3)
  - 분야 Agent 하나, 모르는 말은 분류 호출, 분류 실패면 일반 Agent, 넘기기 1회
  - 섞인 질문은 두 Agent 동시, find 뒤 한 번 더, 잘못된 호출은 낸 Agent에게
  - 영상 격리, 이어지는 질문은 직전 분야, 한 Agent 실패에도 나머지 결과
  - 기록(evidence.orch·last_domain), Agent 규칙 유출 차단

## 3. 불변 조건

```
INV_SEEDS=300 INV_STEPS=20 pytest tests/test_invariants.py               # 지금 경로
AGENT_ORCH=1 INV_SEEDS=300 INV_STEPS=20 pytest tests/test_invariants.py  # 오케스트레이션 경로
```
기대: 두 경로 모두 I1~I9 위반 0(12-04: 둘 다 300/300). 오케스트레이션 경로에서도 대상 고정, 맥락 격리, 폼 카드 존재가 지켜진다.

## 4. 로컬 다리 시나리오

```
SCENARIO_FILE=<시나리오.json> SCENARIO_BRIDGE=<다리 폴더> SCENARIO_OUT=<기록.jsonl> pytest tests/test_scenarios_bridge.py
```
- 시나리오는 기존 16개와 오케스트레이션용 8개다(섞인 질문, 분야를 바꾸는 이어지는 질문, 넘기기, 영상, 불러오기 직후 이어지는 질문).
- 기대: 위반 0. 각 턴의 `orch.domains`와 `by`가 기대와 같다.
- 다리에 보이는 프롬프트 길이가 Agent별로 10% 이하다.

## 프롬프트·도구 정의를 고칠 때마다 (팀 리뷰 12-04 반영)

1. 문장을 더하기 전에 같은 33문항(12-03 측정 세트)으로 고치기 전과 뒤의 도구 선택 정확도를 비교한다.
2. 실제 모델로 잴 때는 실행 전에 `예상 비용 × 호출 수 = 합계`를 최소~최대 범위로 알리고 동의를 받는다. 비용 상한(`--max-cost`)을 건다.
3. 줄였는데 정확도가 같거나 오르면 줄인 쪽을 남긴다.
4. 운영 캐시 적중은 `app.v_agent_turn.tokens_cache_read`로 확인한다.

## 5. 실제 Haiku (동의 후 1회)

- 12-03 측정 33문항을 같은 방식으로 다시 잰다.
- 예상 비용: $0.10 ~ $0.40 (12-03 실측 $0.24. 프롬프트가 줄면 그보다 내려가고, 분류 호출이 붙으면 올라감).
- 기대: 정답 27/33 이상(SC-005).
