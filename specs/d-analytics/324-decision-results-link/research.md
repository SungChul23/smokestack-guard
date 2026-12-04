# Research: 324 판정 결과 연결

## R1. 어디서 읽나: RDS `ml.*`(복사본)

- **Decision**: 운영 RDS의 `ml.decision`·`ml.explanation`·`ml.run`을 읽는다. 결과 버킷 `gold/`는 읽지 않는다.
- **Rationale**
  - 에이전트와 API는 이미 RDS에 붙어 있고, `tms_app`에 `ml` SELECT가 있다(009).
  - 12-03 20:30 기준 26만 행이 쌓여 있다.
  - 019도 "화면용 복사본"으로 이 표를 만들었다.
- **Alternatives**: S3 `gold/decisions/` 직접 읽기는 새 권한과 지연이 생겨 버렸다.

## R2. 도구 모양: 2개(판정 상태 + 근거 후보는 하나로)

- **Decision**
  - `decision_status`에 `view`(`status` 기본 | `cause`)와 범위 칸(`scope`·`name`·`target`)을 둔다.
  - `forecast`는 새 도구로 둔다(`scope` any, `pollutant`, `top_n`).
- **Rationale**
  - 근거 후보는 판정 상태의 한 화면이다. 질문도 "왜 경고야"처럼 판정 질문과 겹친다.
  - 도구 수를 늘리면 Haiku의 도구 고르기가 어려워진다(12-03 재측정).
  - 목록(곧 넘을 곳)은 굴뚝 하나 질문과 결과 모양이 달라 따로 둔다.
- **Alternatives**: 도구 3개는 도구 설명이 겹쳐 버렸다. `attention`에 칸을 더하는 방식은 실측과 예측이 섞여 원칙 VI에 어긋나 버렸다.

## R3. '곧 넘을 곳'의 기준: 순위 + 개수

- **Decision**
  - 목록은 단계 높은 순 → 진입 확률 높은 순으로 상위 N곳(기본 10)만 보인다.
  - 확률 0.5 이상인 굴뚝 수와 주의 이상인 굴뚝 수는 따로 센다.
- **Rationale**
  - 운영 최신 시각에 NOx 확률 평균이 0.443이다. 기준값으로 자르면 수백 곳이 걸린다.
  - 정밀도 19%(019 채점)라 확률로 경보를 단정하면 안 된다.
- **Alternatives**: 기준값 목록은 너무 많고 오해를 부른다. 확률 순만 쓰면 이미 초과·위험인 굴뚝이 뒤로 밀린다.

## R4. 최신 기준 시각과 늦어짐 판정

- **Decision**
  - 판정은 `ml.decision`의 범위 안 최신 `measured_at`을 쓴다(물질마다).
  - 늦어짐은 그 시각이 `obs.measurement_30m`의 최신 시각보다 60분 넘게 뒤일 때로 정한다.
- **Rationale**: 예약 :20·:50, 적재 :15·:45라 보통 0~30분 차이다. 1시간이 넘으면 실행 실패나 멈춤이다.

## R5. 문구 표

- **Decision**: `app/tools/ml_labels.py`에 판정 이유 7종과 피처 22종의 문구를 둔다. 모르는 이름은 원래 이름 그대로 둔다.
- **Rationale**
  - 운영 실제 목록(12-03 SQL)을 그대로 덮는다.
  - 피처 이름은 C의 ML-ready 계약(`ratio_rolling_max_3h` 등)이 정하고, 이름만 보고도 뜻이 정해진다.
  - 모델이 바뀌어 새 이름이 나와도 깨지지 않는다.
- 판정 이유 문구
  - `normal` 정상 범위
  - `status_not_ok` 측정 상태 이상(점검·미수신 등)
  - `insufficient_history` 판정에 필요한 이력 부족
  - `current_caution`·`current_warn`·`current_danger`·`current_exceed`: 지금 비율이 기준의 70·80·90·100% 이상
  - E가 모델 규칙을 더하면 이름을 표에 더한다(없으면 원래 이름이 보임).

## R6. 확률 표시

- **Decision**: 진입 확률은 "60분 안 기준 90% 진입 확률(모델 추정, 참고)"로 보인다. %는 정수로 한다. 예측 비율이 결과 전체에서 비면 칸을 숨긴다.
- **Rationale**
  - 라벨 정의는 019 R13(진입 = +30·+60분 중 하나라도 비율 ≥ 90)이다.
  - 지금 회귀 모델이 없어 예측 비율은 0곳이다.

## R7. 대시보드 API 모양

- **Decision**
  - `GET /api/decisions`는 `{as_of, items: {화면 키: {nox?: {stage, prob, at}, sox?: …}}}`를 돌려준다.
  - 최신 기준 시각(max measured_at)이 같으면 캐시한다(기존 `_cached`).
  - 화면 키는 `/api/day`와 같은 `stack_keys` 규칙을 쓴다.
- **Rationale**: 화면이 `/api/day`와 같은 키로 바로 겹쳐 그릴 수 있다. 판정이 30분마다 바뀌므로 캐시가 맞다.

## R8. 시험 데이터

- **Decision**: 시험용 DB(마이그레이션 전부)에 `ml.run` 1~2행, `ml.decision` 여러 행, `ml.explanation` 행을 넣는 fixture를 둔다. 조합은 단계 6종, 확률 null, 예측 null, 설명 없음, 오래된 판정이다.
