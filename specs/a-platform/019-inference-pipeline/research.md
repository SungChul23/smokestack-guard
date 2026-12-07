# Research: 추론 파이프라인 틀

## R0. 멘토 자료와 비교 (2026-11-30 개정의 근거)

참고: 멘토 강의 자료 `songnode/202610_T-Academy-01/20261201` — 04 모델 서빙, 05 MLflow·MLOps, 06 Batch Serving. "스택을 그대로 따를 필요는 없고 챙길 것은 챙긴다"는 방침으로 비교했다.

| 멘토 제안 | 우리 설계 | 판단 | 이유 |
|---|---|---|---|
| 30분 Batch Serving을 먼저 | 30분 예약 → 상태 머신 | 같음 | 데이터가 30분 단위, API 서버 상시 운영 불필요 |
| Airflow로 주기 실행·재처리 | EventBridge Scheduler + Step Functions | 대체 | 역할 같음. 다른 파이프라인(012·008)과 같은 도구, MWAA는 상시 과금 |
| Bronze → Silver → Gold(ML Feature) | Bronze → C `to_silver` → C `to_ml_ready`(PR #61) | 같음 | 학습과 같은 규칙(학습-서빙 불일치 방지) |
| 모델 + 메타데이터 + 평가 결과 함께 보관 | `model.joblib` + `metadata.json` + `metrics.json` (E 학습 결과) | 같음 | 이미 그 형식 |
| MLflow Tracking·Model Registry | 슬롯 변수 = 승인된 모델, 판정·예측에 모델 버전 기록 | 보류 | 학습·실험 관리는 E 영역. 관리형 MLflow는 서버 상시 과금이라 비용 확인 전 도입 안 함. 필요하면 SageMaker Model Registry(무료) 검토 |
| SageMaker Endpoint로 관리형 서빙 | 슬롯별 서버리스 엔드포인트 | 같음 | 쓴 만큼 과금, 30분 1회 호출에 맞음 |
| **모델은 예측, Python Rule Engine이 최종 판정** | **판정 단계(decide Lambda) + 규칙 파일** | **채택 (개정)** | 모델은 확률·예측값만 안다. 현재 값 초과, 데이터 부족, 분류·회귀 엇갈림은 규칙으로 정해야 한다. 판정을 한 곳에 모아 이유·규칙 버전을 남긴다 |
| 데이터 부족·모델 오류 → "판단 보류" | 추론 조건 미달 행도 판정 → "판단 보류" + 이유 | 채택 (개정) | 전에는 조용히 빠졌다. 사용자가 "왜 판정이 없는지" 볼 수 있어야 한다 |
| 예측 시점 입력·예측값·모델 버전·최종 판정·실제 값 저장 | 피처 파일, 예측 파일, 판정 파일·표(모델·규칙 버전), 예측-실제 연결 뷰 | 채택 (개정) | 판정·규칙 버전과 실제 값 연결이 빠져 있었다 |
| 예측값과 실제값 비교로 Model Drift 확인 | `ml.v_decision_outcome` 뷰 (60분 안 최대 비율·진입, 60분 뒤 비율) | 채택 (개정) | `obs`가 이미 RDS에 있어 뷰 하나로 된다 |
| Gold / Iceberg + PostgreSQL에 결과 저장 | 결과 버킷 `gold/` 경로(정본) + RDS `ml`(복사본) | 채택 (이름) | 멘토 그림의 Gold와 같은 자리. Iceberg는 행 수가 작아 쓰지 않음 |
| Shadow Testing·Rollback | Rollback = 슬롯·코드 경로 되돌리기 | Rollback 같음, Shadow는 후속 | 나중에 "저장만 하고 판정에 안 쓰는 슬롯"으로 붙일 수 있다 |
| Grafana·Slack 알림 | OpenSearch Dashboards(014)·SNS 메일 | 대체 | 이미 운영 중인 도구 |
| Latency·Error Rate·Missing Rate 모니터링 | 단계 로그(소요 ms, 판정별 수, 판단 보류 수) → 로그 검색 | 같음 | 014 로그 검색에서 본다 |
| FastAPI + ECS 실시간 API, Streaming, 강화학습 | 하지 않음 | 범위 밖 | 멘토 자료도 2~4단계 확장으로 둠. 설비 조작 이력이 없어 강화학습 불가 |
| LSTM용 Scaler 등 전처리 파일 | 해당 없음 | — | XGBoost는 스케일링 불필요. LSTM을 쓰면 추론 코드(E)가 처리 |

## R1. 피처 입력: Bronze를 읽고 대시보드 적재의 읽기 함수를 그대로 쓴다

- 결정: 피처 Lambda는 원본 버킷 `tms_cleansys/`에서 최근 4시간(수집 시각 기준) 스냅샷을 읽는다. 읽기는 `services/dashboard-load/load.py`의 `read_recent`(C의 `ktms.read_bronze` + `ktms.to_silver`, `_SUCCESS` 있는 폴더만)를 zip에 함께 넣어 그대로 부른다. 그 결과에 C의 `to_inference_features(silver, data_source="ktms")`를 적용한다.
- 근거:
  - PR #61 시험이 `ktms.to_silver(raw)` → `to_inference_features` 순서를 쓴다. 입력 계약이 Silver 행이다.
  - `to_ml_ready`가 `stack_code`를 `지역|사업장|굴뚝번호`로 만든다(`load.stack_key` 주석: "ML-ready의 stack_code와 같은 규칙"). 그래서 피처 결과의 `stack_code`가 곧 `stack_key`다.
  - 대시보드 적재도 같은 4시간 창을 쓴다(`recent_hours = 4`).
- **판정 대상 전체**: 판정은 피처가 나온 행만이 아니라 기준 시각(`as_of`)에 Silver 행이 있는 모든 굴뚝·항목(nox·sox)이다. `to_ml_ready`가 받지 않는 행(점검·통신불량 등 상태 이상)은 피처가 없으므로, 피처 Lambda가 Silver의 `as_of` 행(상태·현재 비율)을 기준으로 피처를 왼쪽 결합해 한 파일로 남긴다. 그래야 "판단 보류(상태 이상)"를 이유와 함께 낼 수 있다(spec FR-014, SC-007).
- 대안: RDS `obs`(칼럼 다르고 복사본), Silver Iceberg(매일 03:00 갱신이라 늦음), 읽기 코드 새로 작성(012와 어긋날 수 있음).

## R2. 새 데이터 확인: 수집기 상태 파일과 추론 상태 파일 비교

- 결정: 확인 Lambda는 `tms_cleansys/_state/latest.json`의 `last_changed_at`을 읽어, 결과 버킷 `state/latest.json`의 `source_changed_at`보다 새로우면 진행한다. 실행 입력 `force: true`면 항상 진행한다.
- 근거: 수집기는 해시가 바뀔 때만 원문을 저장하고 `last_changed_at`을 바꾼다. 빈 응답이 계속되는 동안(11-27~)에는 바로 "새 데이터 없음"이 된다. 파일 두 개만 읽어 VPC·pandas가 필요 없다.
- 상태 파일은 흐름 마지막에 상태 머신이 직접 쓴다(`aws-sdk:s3:putObject`). 실패한 실행은 상태를 바꾸지 않으므로 다음 예약이 다시 시도한다.

## R3. Lambda 5개와 VPC 배치

| Lambda | VPC | 하는 일 |
|---|---|---|
| `tms-inference-precheck` | 밖 | 상태 파일 2개 비교 |
| `tms-inference-features` | 밖 | Bronze → Silver → 피처, 판정 대상 전체 파일 |
| `tms-inference-invoke` | 밖 | 활성 슬롯 호출. VPC 안이면 SageMaker 인터페이스 엔드포인트(월 약 $15/AZ)가 필요 |
| `tms-inference-decide` | 밖 | 규칙 파일로 판정(순수 계산, S3만) |
| `tms-inference-save` | 안(app 서브넷, `tms-loader` 보안그룹) | 판정·예측을 RDS로, 단계 상승·알림 중복 방지 |

- 확인과 피처를 합치면 "새 데이터 없음"일 때도 pandas 레이어 콜드 스타트를 매번 낸다. 나눠 둔다.
- 판정을 저장과 나누는 이유: 판정은 RDS 없이 S3에 정본으로 남아야 하고(RDS가 꺼진 dev에서도), 규칙 변경과 DB 저장 변경이 서로 영향을 주지 않으며, 순수 계산이라 시험이 쉽다.
- 저장은 대시보드 적재와 같이 상태 머신이 RDS 존재·상태를 먼저 확인하고(`rds:describeDBInstances`), 꺼져 있으면 저장만 건너뛴다.

## R4. SageMaker 자원: 슬롯별 모델·서버리스 설정·엔드포인트, 코드 경로가 비면 0개

- 결정: `for_each = local.active_slots`(코드 경로와 슬롯 경로가 모두 채워진 것만)로 `aws_sagemaker_model` → `aws_sagemaker_endpoint_configuration`(serverless_config) → `aws_sagemaker_endpoint`를 만든다.
- 컨테이너: 학습과 같은 이미지 `366743142698.dkr.ecr.ap-northeast-2.amazonaws.com/sagemaker-scikit-learn:1.9-0`(학습 잡 `describe-training-job`으로 확인). 환경 변수 `SAGEMAKER_SUBMIT_DIRECTORY = <inference_code_uri>`, `SAGEMAKER_PROGRAM = inference.py`.
- 서버리스 기본값: 메모리 2048MB, 최대 동시 실행 1. 변수로 둔다.
- 엔드포인트 설정은 바꿀 수 없어 이름에 내용 해시를 붙이고 `create_before_destroy`로 교체한다.
- 실행 역할 `tms-sagemaker-inference`를 새로 만든다(E의 콘솔 역할은 범위가 넓음). 모델 파일은 E의 학습 버킷 경로를 읽고, 추론 코드는 결과 버킷 `code/`를 읽는다.
- 엔드포인트 로그 그룹 `/aws/sagemaker/Endpoints/<이름>`은 슬롯이 채워질 때 이 스택이 미리 만든다(14일). 로그 검색 구독은 그 뒤(후속)에 더한다. 없는 그룹을 구독 대상에 넣으면 apply가 실패한다.
- 확실하지 않은 것: `requirements.txt`의 xgboost 설치가 콜드 스타트에 더하는 시간. 추론 코드가 온 뒤 잰다(quickstart §6). 길면 xgboost를 미리 넣은 이미지를 ECR에 둔다.

## R5. 호출 Lambda와 엔드포인트 사이 약속

- 결정: 호출 Lambda는 슬롯의 항목 행 중 추론 조건을 만족하는 것만 JSON으로 보내고, 응답은 해석하지 않고 슬롯별 파일로 보관한다. 약속은 `contracts/inference-endpoint.md`.
- 500행씩 나눠 보낸다(서버리스 요청 4MB·60초 한도 안).
- 일시 오류는 Lambda 안에서 3번까지 재시도, 그래도 실패하면 그 슬롯만 `failed`.
- 응답 최소 칸: 행 식별(`stack_key`, `item`, `measured_at`), `model_id`, 분류는 `entry_prob_60m`, 회귀는 `pred_ratio_60m`, 설명 `explanation` 목록(선택). **단계·임계값 적용 결과는 받지 않는다**(판정은 decide 한 곳, R11). 피처는 이름 붙은 JSON으로 보낸다. 2026-11-30 A 결정(개정: ②를 "추론 코드는 숫자만"으로 바꿈).

## R6. 단계 변경 알림의 멱등성

- 결정: `ml.alert_sent (stack_key, item, measured_at)` 기본 키. 저장 Lambda는 판정 단계가 직전 기준 시각보다 오른 행을 `INSERT … ON CONFLICT DO NOTHING RETURNING`으로 넣고, 새로 들어간 행만 `changed`로 돌려준다. 상태 머신은 `changed`가 있을 때만 SNS로 보낸다.
- 순서 `정상(0) < 주의(1) < 경고(2) < 위험(3) < 초과(4)`. "판단 보류"는 순서가 없어 비교하지 않는다(보류로 바뀌어도, 보류에서 돌아와도 알림 없음).
- 판정·예측은 기준 시각 키로 덮어쓴다(늦게 온 정정 반영). 실행 겹침을 막는 잠금은 두지 않는다.

## R7. 화면용 DB: 새 스키마 `ml`과 계정 `tms_inference`

- 결정: 마이그레이션 `services/dashboard-load/migrations/009_ml.sql`에 스키마 `ml`, 표 `ml.run`·`ml.decision`·`ml.prediction`·`ml.explanation`·`ml.alert_sent`, 뷰 `ml.v_decision_outcome`, 계정 `tms_inference`(IAM 인증, `ml` 쓰기·`ref`·`obs` 읽기)를 둔다. D의 `tms_app`에는 `ml` 읽기만 준다.
- 근거: 마이그레이션은 한 곳(012 `migrate`)에서 순서대로 적용한다. 계정을 따로 두면 추론 Lambda가 `obs`를 바꿀 수 없다.

## R8. 로그 검색 연결

- `tms-log-search`의 `pipeline_log_groups`에 Lambda 로그 그룹 5개, `state_machines`에 `tms-inference`를 더한다. `tms-inference`를 먼저 apply해야 로그 그룹이 있다.
- 로그는 요약 한 줄 JSON(`stage`, `run_id`, `as_of`, 스냅샷 수, 굴뚝 수, 대상 수, 판정별 수, 호출 슬롯, 소요 ms)만.

## R9. 비용

| 자원 | 꺼 둔 동안 | 30분 예약을 켠 뒤 (하루 48회) |
|---|---|---|
| Step Functions Standard | 0 | 약 12전이 × 48 ≈ 580 전이/일 ≈ $0.015/일 |
| Lambda 5개 | 0 | 대부분 "새 데이터 없음"이거나 수십 초. 월 $1 미만 |
| SageMaker 서버리스 | 0 (코드·슬롯 비면 자원 없음) | 슬롯 4개 월 $1~3 예상 |
| 결과 버킷 | 0 | 실행당 수백 KB. 판정·예측 연 수 GB 미만(월 수십 센트), 피처 90일 삭제 |
| CloudWatch 로그 | 0 | 14일 보존, 하루 수 MB 미만 |

## R10. PR #61과 main의 어긋남 (2026-11-30 머지 뒤 이 브랜치에서 수정)

- 확인: main의 `src/` 위에서 #61 시험 5개 중 1개(`test_latest_slot_features_match_full_history`) 실패. 22개 피처는 같고 `partial_history_usable`만 다르다(3시간 창 = False, 전체 이력 = True).
- 원인: #61(11-28)은 `INFERENCE_COLUMNS = COLUMNS - 라벨 4개`. 그 뒤 #88·#89가 `COLUMNS`에 `partial_history_usable`을 더했다. 이 칸은 라벨이 있어야 True가 될 수 있어 추론 시점에는 계산할 수 없다.
- 처리: `LABEL_COLUMNS`에 더해 추론 결과에서 뺐다(T005, 5개 통과). C 리뷰는 이 PR에서 받는다.
- 남은 질문 → 결정(2026-12-01): SOx 분류만 부분 이력 행을 추론에 넣는다. `partial_history_usable`은 라벨이 필요해 추론 때 쓸 수 없으므로, 부분 이력 행은 `inference_eligible = false` + 피처(빈칸 null) + E가 요구하는 증빙 `history`로 보낸다(R14).

## R11. 판정(룰 엔진): 규칙 파일 + 위에서부터 처음 맞는 규칙

- 결정: decide Lambda가 판정 대상 전체(R1)와 슬롯별 응답을 굴뚝·항목·기준 시각으로 합친 뒤, 규칙 파일의 규칙을 위에서부터 보고 처음 맞는 규칙의 단계로 정한다. 판정마다 단계·규칙 이름·규칙 버전·모델 버전·쓴 값을 남긴다.
- 규칙 파일: `services/tms-inference/rules.json`(저장소, PR로 변경, E 리뷰 — CODEOWNERS). decide zip에 함께 넣어 배포한다. JSON인 이유: Lambda 기본 환경에 YAML 해석기가 없고 패키지를 늘리지 않기 위해(원칙 운영 제약). 원칙 V의 `rules.yaml`과 같은 역할이다.
- 조건 칸은 정해진 것만 쓴다(알 수 없는 칸·단계면 실패, FR-019): `status_not_ok`, `eligible`, `has_model`, `ratio_gte`·`ratio_lt`(현재 비율), `prob_gte`(분류 확률, 슬롯 항목 기준), `pred_gte`·`pred_lt`(회귀 예측값). 한 규칙의 조건은 모두 만족해야 맞는다(AND).
- 처음 규칙(v0, 모델 없이도 판정): ① 상태 이상 → 판단 보류 ② 추론 조건 미달 → 판단 보류 ③ 현재 ≥ 100 → 초과 ④ 현재 ≥ 90 → 위험 ⑤ 현재 ≥ 80 → 경고 ⑥ 현재 ≥ 70 → 주의 ⑦ 나머지 → 정상. 모델 규칙(확률 임계값·예측값 구간과 그 위치)은 E가 정하면 ③과 ④ 사이 등에 더한다. 현재 값 경계(70·80·90·100)는 팀에서 이미 쓰는 단계 값이다.
- 근거: 멘토 자료의 "Rule Engine이 최종 판정"(R0). 모델이 알 수 없는 것(모델에 안 간 굴뚝, 이미 넘은 값, 분류·회귀 엇갈림)을 한 곳에서 정하고, 임계값을 바꿀 때 추론 코드를 다시 배포하지 않는다.
- 대안: 추론 코드 안에서 단계까지 정함(이전 결정) — 모델에 안 간 굴뚝을 판정할 수 없고, 판정이 두 곳에 생긴다. 저장 Lambda 안에서 판정 — RDS가 꺼지면 판정도 안 남는다.

## R12. 결과 버킷: 새 버킷 `smokestack-tms-inference-952900391026`

- 결정: 이 스택이 버킷을 만든다(퍼블릭 차단, 버전 관리, SSE-S3). 경로:

```
gold/features/dt=YYYY-MM-DD/<run_id>.json.gz      판정 대상 전체(피처 + 현재 상태) — 원본에서 다시 계산 가능, 90일 뒤 삭제
gold/predictions/dt=YYYY-MM-DD/<run_id>/<slot>.json  엔드포인트 응답 원문 — 정본, 지우지 않음
gold/decisions/dt=YYYY-MM-DD/<run_id>.json.gz     최종 판정 — 정본, 지우지 않음
state/latest.json                                  마지막 성공 실행
code/<버전>/sourcedir.tar.gz                       추론 코드 (E 작성, 사람이 올림, 덮어쓰지 않음)
```

- 근거:
  - 판정·예측은 정본이므로 지우면 안 된다(FR-025). 이전 설계(30일 삭제)는 이와 모순이었다.
  - SageMaker 기본 버킷은 SDK가 만든 버킷이라 코드에 없고, E의 학습 결과가 섞여 있다. 수명 주기 규칙을 넣으면 기존 규칙을 통째로 덮어쓸 위험이 있다.
  - 원본 버킷은 수명 주기 규칙 금지·수집 주체만 쓰기 원칙이 있어 추론 결과를 두기에 맞지 않는다.
  - `gold/`는 멘토 자료의 Gold 계층(피처·최종 판정)과 같은 자리라 설명이 쉽다.
- Terraform 상태는 그대로 상태 버킷(`smokestack-tfstate-…`, `stacks/tms-inference/terraform.tfstate`)에 둔다. 결과 버킷과 상관없다.
- 모델 파일(`model.tar.gz`)은 E의 학습 버킷에 그대로 두고 경로만 가리킨다.

## R13. 예측-실제 연결 뷰

- 결정: `ml.v_decision_outcome` = `ml.decision` 각 행 + 같은 굴뚝·항목의 `obs.measurement_30m`에서 기준 시각 뒤 30·60분 관측 → `actual_max_ratio_60m`, `actual_entry_60m`(≥ 90), `actual_ratio_60m`. 분류·회귀 예측값(`ml.prediction`)도 옆에 붙인다. 관측이 아직 없으면 null.
- 근거: 멘토 자료의 예측-실제 비교(Model Drift). `obs`가 이미 RDS에 있어 표를 새로 채우지 않고 조회로 된다. 라벨 정의는 학습과 같게 한다(`label_entry_60m` = 다음 2칸 중 하나라도 ≥ 90, `label_ratio_60m` = 2칸 뒤 값).

## R14. E 추론 코드(PR #100) 연결 (2026-12-01)

- 대상: `services/ml-inference/inference.py`(E, #98). `model_fn`이 `model.tar.gz` 안의 3개 파일을 검사해 불러오고, `predict_fn`이 분류 확률·회귀 예측값·XGBoost 내장 SHAP 상위 3개를 돌려준다. 입력이 조금이라도 이상하면 **묶음 전체를 거부**한다(fail-closed).
- A가 맞춘 것(E 코드는 그대로):
  - 요청 `{"rows": [...]}`만. 행: `stack_key`, `item`, `as_of`(KST `+09:00`), `feature_valid`, `inference_eligible`, `features`(22개, 빈 값 null), 부분 이력 행은 `history` 추가.
  - 분류 슬롯은 현재 비율 < 90 행만(분류 모델은 90% 미만에서 학습, E 코드는 섞이면 묶음 거부).
  - 응답 `{"predictions": [...]}`, 행마다 `model_id`·`as_of`. invoke가 `as_of`를 우리 키 `measured_at`으로 되돌려 저장해 decide·save는 키를 바꾸지 않는다.
  - SHAP `shap = {status, contribution_unit, base_value, raw_margin, top3[{feature, value, value_unit, contribution}]}` → `ml.prediction` 칸 4개 + `ml.explanation.value_unit` (마이그레이션 010).
- SOx 부분 이력(`history`): features Lambda가 같은 Silver 행에서 최근 6칸(현재, -30 … -150분)을 골라 붙인다. ok 칸은 `{as_of, ratio_pct, measure_value, standard_value, status:"ok", unit:"ppm"}`, ok가 아니거나 없는 칸은 null(피처 lag도 null이라 일치). K-TMS Silver에 단위 칼럼이 없어 학습과 같이 `ppm`. E 검사를 통과하지 못할 모양(현재·30분 전 없음, 90% 이상, 기준치 변경, 빈칸 없음)이면 붙이지 않고 판단 보류로 둔다. `ratio_pct`는 피처와 같은 계산(Silver `ratio × 100`)이라 E의 정확 비교(`!=`)를 통과한다.
- 부분 이력 행은 `sox_clf`에 **따로 묶어** 보낸다. E가 한 행 때문에 묶음 전체를 거부하므로, 부분 이력 묶음이 실패해도 완전 이력 결과는 남긴다(`slots.sox_clf.partial_status`).
- 판정 규칙 v1: `insufficient_history`를 `eligible=false AND has_model=false`로 바꿔, 모델 결과가 온 부분 이력 행은 판단 보류로 끝내지 않는다.
- 로컬 검증(서빙 버전 환경: Python 3.12, xgboost 3.4.1, scikit-learn 1.9.0, pandas 2.2.3): 실제 모델 4개(N3-C·S3-C·N1-R·S1-R) + 실제 피처로 invoke → E 코드 → decide → save 변환까지 `tests/test_e100_integration.py`.
  - 11-27 14:30 칸: 분류 1,515·642행, 회귀 1,523·643행, 500행씩 묶음, 모델 규칙(`model_entry`·`model_ratio_warn`)이 실제로 걸림.
  - 12-01 09:30 칸: SOx 부분 이력 109행이 E 검사를 모두 통과(`history_cohort = partial`), 판단 보류 109건 감소. 저장 변환 `ml.prediction` 5,207행 · `ml.explanation` 15,621행.
  - 계산 시간은 작다(모델 불러오기 ≈ 1.4초 첫 회, 1,500행 예측+SHAP ≈ 0.3초). 콜드 스타트는 컨테이너 기동·requirements 설치가 대부분일 것 → requirements는 xgboost만으로 먼저 재 보고, 길면 xgboost를 넣은 이미지를 ECR에 둔다.
- E에게 확인·제안(리뷰 댓글): requirements 축소, ok가 아닌 칸을 `history` null로 보내도 되는지, 행 단위 거부(묶음 전체 거부 대신), Python 3.12 요구는 실제로 3.9+면 충분.

## R15. 알림 동작 확인 (2026-12-01 실데이터 수동 실행)

- 09:30 칸 실행에서 단계 상승 알림 68건: 직전 판정이 전날 17:00(예약을 꺼 둬 16시간 반 공백)이라 밤새 정상 → 아침 가동으로 오른 굴뚝이 모두 "상승"으로 잡힘. 알림 비교는 "판단 보류가 아닌 가장 최근 판정"이고 시간 제한이 없다.
- 10:00 칸 실행 42건: 결정 파일 비교로 41건은 실제 30분 사이 상승(정상→주의 22, →경고 11, →위험 5, →초과 3), 공백 때문인 것은 1건. 같은 30분에 39건은 내려갔고, 오른 것 중 22건은 70·80% 경계 ±3%p 안에서 오르내림.
- 결정: 고치지 않는다. 예약은 24시간 켜 둘 예정이라 공백 뒤 몰림은 처음 켤 때·긴 수집 공백 뒤 한 번뿐이다. 아침 시간대 "정상→주의" 메일 양은 예약을 켠 뒤 실제로 보고, 많으면 "경고 이상만 메일"(ALERT_SQL 조건 한 줄)이나 60분 안 직전 판정만 비교하는 제한을 넣는다.

## R16. 서빙 이미지(ECR)와 첫 실가동 (2026-12-01)

- AWS sklearn 1.9-0 이미지 + `requirements.txt`(xgboost만)로 `sox_clf` 엔드포인트를 만들었더니 **시작 실패**: 서버리스 컨테이너는 일반 사용자로 돌고 `/opt/venv`가 읽기 전용이라, 켜질 때 `pip install`이 `Permission denied`. 이 컨테이너는 추론 코드(sourcedir)도 `pip install .`로 설치하므로 requirements를 비워도 같은 문제가 난다.
- 결정: AWS 이미지에 xgboost 3.4.1을 미리 넣고 `site-packages`만 쓰기 가능하게 연 이미지를 우리 ECR(`tms-inference-serving`, 태그 덮어쓰기 금지)에 둔다(`services/tms-inference/serving-image/Dockerfile`). 빌드·푸시는 사람이 한다.
  - SageMaker는 OCI image index를 받지 않는다(`Unsupported manifest media type`). `docker build --provenance=false --sbom=false`로 단일 매니페스트를 올린다. 첫 태그는 index로 올라가 `-r2`를 쓴다.
  - 묶음의 `requirements.txt`에 xgboost가 남아 있어도 "already satisfied"로 넘어간다. E 원본처럼 버전을 고정한 6개를 넣으면 켜질 때마다 다른 버전을 설치하려 하므로 xgboost만(또는 비움) 둔다.
- 콜드 스타트: 컨테이너 시작 → 서버 준비 약 35초(로그), 6분 유휴 뒤 첫 호출 22초(직접 호출·파이프라인 invoke 단계 모두 22초). invoke Lambda 제한 300초 안. 6분 만에 내려가므로 30분 주기는 매번 콜드 스타트로 본다. 500행 묶음 응답 0.5초.
- 첫 실가동(실행 `20261201T1230-45f22617`, 12:30 칸, 2분 17초 성공): `sox_clf` 완전 이력 614행 + 부분 이력 111행 ok, `ml.prediction` 725행(`history_cohort` complete 614 · partial 111, `shap_status` available, `log_odds`), `ml.explanation` 상위 3.
- 채점(`ml.v_decision_outcome`, 13:00·13:30 실제): 모델에 보낸 SOx 725행 중 실제 90% 진입 0건 → 맞춤(미진입) 680, 헛경보 3, 놓침 0, 채점 불가 42. 재현율은 표본이 없어 잴 수 없다. SOx는 중앙값이 기준의 3%라 진입 사례가 드물다(NOx 33%). 룰 단계는 위험도를 잘 나눈다(60분 안 진입: 초과 50%·위험 38%·경고 13%·주의 0%·정상 0.05%).
- 모델이 볼 기회가 없던 위험이 있다: 12:00 칸이 비어 부분 이력 조건(현재·30분 전 필수)을 못 맞춘 SOx 굴뚝이 1.4% → 94.6%로 급등. 채점은 모델 커버리지와 함께 본다.
- rules v1은 현재 비율만 보므로 확률은 저장만 된다. 예측을 판정·알림·화면에 쓰려면 확률 규칙(예: 임계 이상이면 경고)이 필요하다 — E와 정한다.


## R17. NOx 분류 슬롯(N4.1-C)과 채점 (2026-12-01)

- 슬롯 `nox_clf` = N4.1-C(V4, K-TMS 실측만 학습, 6칸 완전 이력, 임계 0.389). `model.tar.gz` 안 파일이 하위 폴더에 있고 메타데이터 형식(V4)이 S3-C와 다르지만 E 코드(`rglob`)가 그대로 읽는다(로컬 확인 뒤 apply). 이미지·코드는 그대로.
- 실행 `20261201T1530-4b7725a0`(15:30 칸, 2분 48초): NOx 1,680행(24.8초) + SOx 750행·부분 이력 158행(30.3초)을 순서대로 호출, 예측 2,588행. 순차 호출이라 invoke 58초(T050 병렬이면 약 30초).
- 채점(16:00·16:30 실제, 모델에 보낸 NOx 1,680행): 맞춤(진입) 5, 맞춤(미진입) 1,579, 놓침 6, 헛경보 21, 채점 불가 69. 재현율 45%(5/11)·정밀도 19%(5/26)·헛경보율 1.3% — E 학습 시험 구간(55%·18%·약 1%)과 같은 수준.
  - 놓침 6 중 4는 확률 0.19~0.32(임계 바로 아래), 2는 3시간 흐름에 징후가 없는 급등(25 → 152%, 45 → 107%).
- 15:30에 90% 미만이던 NOx 중 60분 안 실제 진입 23건의 절반(12)은 모델이 볼 수 없었다: 상태 이상 10(직후 140~247% 고농도, 한 사업장 굴뚝 4개 동시), 6칸 이력 부족 2. 모델 밖 규칙("상태 이상 → 정상 복귀 직후" 표시)과 NOx 부분 이력이 개선 여지다.
- 확률을 알림에 그대로 쓰면 NOx만 회차당 헛경보 약 20건(하루 수백 건, E 측정 약 330건/일과 맞음). 사전 경고는 화면 표시 위주나 연속 조건으로 설계한다.
- RDS가 꺼져 Save를 건너뛴 회차는 S3 gold에만 남는다. gold → RDS 다시 채우기 명령은 아직 없다(T053).

## R18. NOx 분류를 CatBoost N5.1-C로 교체 (2026-12-02)

- 모델: `e-ml-training-5/CatBoost/N5.1-C`(V5.1, CatBoostClassifier, K-TMS 실측만 학습, 임계 0.4989, `catboost_version` 1.2.10).
- E 추론 코드(#100, XGBoost 기준)는 CatBoost를 거부했다. CatBoost는 sklearn 속성(`n_features_in_` = 0, `feature_names_in_` 없음)을 채우지 않아 `model_fn`이 "모델 Feature 수 불일치"로 막았다.
- E가 바빠 **A가 `services/ml-inference/inference.py`에 CatBoost 지원만 더했다(E 확인 필요)**.
  - `model_fn`: CatBoost면 `feature_names_`로 22개 순서, 학습·서빙 `catboost_version` 일치, 분류는 `Logloss`를 확인한다.
  - `_shap_top3`: CatBoost는 `get_feature_importance(type="ShapValues")`로 계산하고 응답 모양은 XGBoost와 같게 했다(출발점 + 22개, log-odds, 상위 3개).
  - 회귀 `prediction_transform`은 넣지 않았다(회귀는 다시 학습 중).
- 서빙 이미지에 `catboost==1.2.10`을 더해 태그 `sklearn-1.9-0-xgb-3.4.1-cb-1.2.10`(1.1GB)로 올렸다. 추론 코드 묶음은 `code/v2/`(requirements xgboost·catboost)다.
- 검증:
  - 로컬: 기존 XGBoost 모델(S3-C 완전·부분 이력, N4.1-C, N4.1-R)은 원본 코드와 응답이 완전히 같다. N5.1-C는 500행 통과, SHAP `available`, raw_margin의 시그모이드가 확률과 같다.
  - 실가동(실행 `20261202T1330-5d76c08a`, 13:30 칸, 2분 9초): `nox_clf` N5.1-C 1,558행(19초), `sox_clf` S3-C 666행 + 부분 이력 222행(27초), 예측 2,446행.
  - 같은 피처로 엔드포인트 응답과 로컬 계산을 비교했다. S3-C(원본 코드) 888행, N5.1-C 1,558행 모두 확률 차이 0, 진입 예측이 일치한다. 이미지·코드 교체가 기존 모델 결과를 바꾸지 않았다.
- 채점은 답지(14:00·14:30)가 RDS에 들어온 뒤 `ml.v_ops_model_score`로 한다(N4.1-C 12-01: 재현율 45%·정밀도 19%).
