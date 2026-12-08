# Research: AI 예측 화면 실데이터 연결 (021)

## R1. 새 서버·새 경로 규칙 대신 기존 대시보드 API에 파일 하나

- **Decision**: `services/dashboard-api/app/forecasts.py`(A)에 라우터를 두고 `main.py`에 `include_router` 한 줄. 경로는 `/api/forecasts/latest`.
- **Rationale**: ALB가 이미 `/api/*`를 API 서버로 보낸다 → 인프라 변경 0. 로그인·DB 풀·압축·로그가 이미 있다. 파일을 나눠 D의 `dashboard.py`와 리뷰 경계가 겹치지 않는다(12-07 결정: ML 결과를 붙이는 부분은 A).
- **Alternatives**: (a) `/api/decisions` 확장 — D 에이전트가 쓰는 모양이 바뀜, 거절. (b) `/api/ml` — 하는 일이 아니라 기술 이름(AGENTS.md 이름 규칙), 이슈·v3 주석과도 다름. (c) 별도 서버/Lambda — 인프라·인증을 새로 만들어야 함.

## R2. 큰 조인 대신 시각 한 점으로 거른 작은 조회 5개 + 파이썬 합치기

- **Decision**: LATEST → DECISION / CLF_PRED / SHAP / OUTCOME / RUN을 따로 실행하고 `(stack_key, item)` 사전으로 합친다.
- **Rationale**: `ml.decision`(4,000) × `ml.explanation`(3개씩) × 직전 채점을 한 SQL로 엮으면 행이 3배로 늘고 결과를 다시 접어야 한다. 모든 표의 기본 키가 `measured_at`으로 시작해 시각 한 점 조회는 인덱스 범위 하나로 끝난다. 합치기는 4,000행 사전 조회라 수 ms.
- **측정(2026-12-08, 로컬)**: 4,000행·근거 12,000개(값은 난수)로 응답 JSON 약 3MB, gzip **538KB**(소수 17자리 그대로) → 비율 2자리·확률 4자리 반올림 뒤 **218KB**(SC-004 300KB 이하). 시험 `test_response_is_gzipped_and_small`이 지킨다. 운영 실측은 quickstart §3에서.
- **Alternatives**: 뷰 하나(`ml.v_forecast_latest`) — 마이그레이션이 늘고 D 대역·A 대역 번호 관리 부담, 그리고 결국 같은 조인. JSON 집계(`jsonb_agg`)로 근거 접기 — 가능하지만 SQL이 길어지고 시험이 어렵다.

## R3. 캐시: 물질별 최신 판정 시각을 열쇠로

- **Decision**: `_cached("forecasts", (nox_t, sox_t), 3600, make)`. 최신 시각 확인 조회(LATEST)는 매 요청 실행.
- **Rationale**: 판정은 30분마다 바뀐다. 같은 시각이면 결과가 같다 → 회차당 한 번 계산(서버마다). 서버 2대여도 열쇠가 같아 서로 다른 값을 주지 않는다. `/api/decisions`와 같은 방식이라 운영 동작을 예측하기 쉽다.
- **Alternatives**: 고정 TTL(예: 5분) — 새 회차 반영이 늦거나 같은 결과를 여러 번 계산.

## R4. 예상 비율은 `ml.decision.pred_ratio_60m` 하나

- **Decision**: 회귀 슬롯을 따로 읽지 않고 판정 행의 `pred_ratio_60m`을 그대로 준다.
- **Rationale**: 019 decide가 `rules.json`의 `primary_reg`(NOx `nox_delta_reg`=N6.2-R, SOx `sox_reg`=S6.3-R)에서 이미 골라 넣었다. N6.2-R 엔드포인트는 복원된 절대 비율을 돌려준다(#125에서 확인). 그래서 NOx·SOx 모두 같은 뜻(60분 뒤 예상 비율 %)이다.
- **Alternatives**: 회귀 슬롯 `values.pred_ratio_60m` 직접 읽기 — 조회 하나 더, 판정과 어긋날 위험.

## R5. 근거는 분류 슬롯 것

- **Decision**: `ml.explanation`에서 `slot IN ('nox_clf','sox_clf')`, `rank <= 3`.
- **Rationale**: 단계를 올리는(AI 사전 예측) 것은 분류다. 화면 질문은 "왜 경고인가". 분류 기여도는 log-odds라 크기보다 방향만 의미 있다 → 계약에 적고 화면은 방향만 보인다. 회귀 근거(%p)는 이번 범위 밖.
- **Alternatives**: 회귀 근거 같이 주기 — 응답 크기 2배, 화면에 두 종류 근거가 섞여 혼란.

## R6. 직전 채점은 019·020과 같은 정의

- **Decision**: 60분 전 판정(같은 굴뚝·물질)의 `actual_entry_60m`(뷰)과 그 시각 분류 예측의 `values.entry_pred_60m = 1`을 비교: 예측 1·실제 참 → 맞춤, 예측 0·실제 거짓 → 맞춤, 예측 0·실제 참 → 놓침, 예측 1·실제 거짓 → 헛경보, 실제 null → 채점 불가. 그 시각에 분류 예측이 없으면(판단 보류·슬롯 실패) `last_outcome = null`.
- **Rationale**: 현황판(020) `ml.v_ops_model_score`와 같은 식이라 화면과 현황판 숫자가 서로 설명된다(원칙 V). "60분 전"은 기준 시각의 60분 뒤 결과가 막 확정되는 가장 최근 회차라 가장 신선한 채점이다.
- **Alternatives**: 확률 ≥ 임계값으로 다시 계산 — 같은 결과지만 정의가 두 곳이 됨. 최근 N회 적중률 — 조회가 커지고 현황판 역할과 겹침.

## R7. 최근 실측 이력은 API에서 빼고 화면이 `/api/day`에서

- **Decision**: 응답에 `history_ratio` 없음. 화면이 이미 받는 `/api/day`(48칸, 같은 화면 키)에서 최근 6칸을 잘라 쓴다. 비율은 화면의 기존 계산(측정값 ÷ 기준값)으로.
- **Rationale**: 같은 데이터를 두 번 보내지 않는다(4,000행 × 6칸 = 24,000값 절약). 조회 하나 줄어든다. 화면에는 이미 그 데이터가 있다.
- **Alternatives**: API에서 `obs.measurement_30m` 6칸 조회 — 간단하지만 중복, 응답이 커짐.

## R8. 지연 판단은 화면에서, 계산 시각 70분 (12-08 바꿈)

- **Decision**: API는 `as_of`(물질별 최신 판정 시각 중 늦은 쪽)와 `generated_at`(그 회차 `ml.run.finished_at` 중 최신)을 준다. 화면이 `지금 − generated_at > 70분`이면 "AI 예측 지연"(`generated_at`이 없으면 `지금 − as_of > 150분`). 띠에는 기준 시각(`as_of`)을 보인다.
- **Rationale**: 추론 :20·:50 실행이라 계산 시각 70분 초과 = 두 번 연속 빠짐. 처음엔 `as_of` 90분이었지만 공개 API 반영 지연 때문에 정상 운영에서도 `as_of`가 82~112분 전이라(2026-12-08 측정) 늘 지연으로 보였다. 데이터가 늦게 오는 것은 추론 고장이 아니므로 계산 시각으로 잰다. API가 판단하면 캐시된 응답의 "지연 여부"가 낡는다 → 판단은 보는 시점에 화면이.
- **Alternatives**: API가 `stale: true` 계산 — 캐시와 충돌.
