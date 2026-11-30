# Research: 추론 파이프라인 틀

## R1. 피처 입력: Bronze를 읽고 대시보드 적재의 읽기 함수를 그대로 쓴다

- 결정: 피처 Lambda는 원본 버킷 `tms_cleansys/`에서 최근 4시간(수집 시각 기준) 스냅샷을 읽는다. 읽기는 `services/dashboard-load/load.py`의 `read_recent`(C의 `ktms.read_bronze` + `ktms.to_silver`, `_SUCCESS` 있는 폴더만)를 zip에 함께 넣어 그대로 부른다. 그 결과에 C의 `to_inference_features(silver, data_source="ktms")`를 적용한다.
- 근거:
  - PR #61 시험(`test_silver_rows_without_a_limit_are_never_eligible`)이 `ktms.to_silver(raw)` → `to_inference_features` 순서를 쓴다. 입력 계약이 Silver 행이다.
  - `to_ml_ready`가 `stack_code`를 `지역|사업장|굴뚝번호`로 만든다(`load.stack_key` 주석: "ML-ready의 stack_code와 같은 규칙"). 그래서 피처 결과의 `stack_code`가 곧 `stack_key`다.
  - 대시보드 적재도 같은 4시간 창을 쓴다(`recent_hours = 4`). 피처는 6칸(3시간)이 필요하고, 1시간은 수집 지연과 실행 누락 여유다.
- 대안:
  - RDS `obs.measurement_30m` — 칼럼 이름이 다르고(`item`, `limit_value`, 상태 번호) 다시 Silver 형식으로 되돌려야 한다. 복사본이라 정본 원칙과도 맞지 않는다.
  - Silver Iceberg `tms_silver2.ktms` — 매일 03:00 갱신이라 30분 추론에 늦다.
  - 같은 읽기 코드를 새로 작성 — 대시보드 적재와 결과가 어긋날 수 있다.

## R2. 새 데이터 확인: 수집기 상태 파일과 추론 상태 파일 비교

- 결정: 확인 Lambda는 `tms_cleansys/_state/latest.json`의 `last_changed_at`(원문이 바뀌어 저장된 마지막 시각)을 읽어, 추론 상태 파일 `s3://<sagemaker 버킷>/serving/state/latest.json`의 `source_changed_at`보다 새로우면 진행한다. 실행 입력 `force: true`면 항상 진행한다.
- 근거: 수집기는 해시가 바뀔 때만 원문을 저장하고 `last_changed_at`을 바꾼다. 빈 응답이 계속되는 동안(11-27~)에는 해시가 그대로라 바로 "새 데이터 없음"이 된다. 파일 하나만 읽어 VPC·pandas가 필요 없다.
- 상태 파일은 흐름 마지막 단계에서 상태 머신이 직접 쓴다(`aws-sdk:s3:putObject`). 실패한 실행은 상태를 바꾸지 않으므로 다음 예약이 다시 시도한다.
- 대안: RDS `ml.run`에서 마지막 기준 시각 읽기 — 확인 단계가 VPC에 들어가야 하고 RDS가 꺼진 dev 상태에서 흐름이 멈춘다.

## R3. Lambda 4개와 VPC 배치

| Lambda | VPC | 이유 |
|---|---|---|
| `tms-inference-precheck` | 밖 | S3 파일 2개만 읽음 |
| `tms-inference-features` | 밖 | S3만 읽고 씀. pandas 레이어 |
| `tms-inference-invoke` | 밖 | SageMaker Runtime 호출. VPC 안이면 인터페이스 엔드포인트(월 약 $15/AZ)가 필요 |
| `tms-inference-save` | 안(app 서브넷, `tms-loader` 보안그룹) | RDS IAM 인증. S3는 기존 게이트웨이 엔드포인트로 읽음 |

- 확인과 피처를 합치면 "새 데이터 없음"일 때도 pandas 레이어 콜드 스타트(수 초)를 매번 낸다. 나눠 둔다.
- 저장은 대시보드 적재와 같이 RDS 존재·상태 확인을 상태 머신이 먼저 하고(`rds:describeDBInstances`), 꺼져 있으면 저장만 건너뛴다(결과 파일은 S3에 남음, FR-017).

## R4. SageMaker 자원: 슬롯별 모델·서버리스 설정·엔드포인트, 코드 경로가 비면 0개

- 결정: `for_each = local.active_slots` (코드 경로가 비어 있지 않고 슬롯 경로가 채워진 것만)로 `aws_sagemaker_model` → `aws_sagemaker_endpoint_configuration`(serverless_config) → `aws_sagemaker_endpoint`를 만든다.
- 컨테이너: 학습과 같은 이미지 `366743142698.dkr.ecr.ap-northeast-2.amazonaws.com/sagemaker-scikit-learn:1.9-0`(학습 잡 `describe-training-job`으로 확인). 환경 변수 `SAGEMAKER_SUBMIT_DIRECTORY = <inference_code_uri>`, `SAGEMAKER_PROGRAM = inference.py`.
- 서버리스 설정 기본값: 메모리 2048MB, 최대 동시 실행 1(30분에 한 번 호출, 계정 서버리스 동시 실행 한도 보호). 변수로 둔다.
- 엔드포인트 설정은 바꿀 수 없어 이름에 내용 해시를 붙이고 `create_before_destroy`로 교체한다(코드 버전을 바꿀 때 엔드포인트가 끊기지 않게).
- 실행 역할 `tms-sagemaker-inference`를 새로 만든다. E의 콘솔 역할(`AmazonSageMaker-ExecutionRole-…`)은 범위가 넓어 쓰지 않는다.
- 엔드포인트 로그 그룹 `/aws/sagemaker/Endpoints/<이름>`은 슬롯이 채워질 때 이 스택이 미리 만든다(보존 14일). 로그 검색 구독은 그 그룹이 생긴 뒤(후속) `tms-log-search` 목록에 더한다. 없는 그룹을 구독 대상에 넣으면 apply가 실패한다.
- 확실하지 않은 것: `requirements.txt`의 xgboost 설치가 콜드 스타트에 더하는 시간. 서버리스 엔드포인트는 VPC 설정이 없으면 인터넷으로 pip 설치가 된다. 추론 코드가 온 뒤 시험에서 잰다(quickstart §6). 길면 xgboost를 미리 넣은 이미지를 ECR에 두는 방법으로 바꾼다.

## R5. 호출 Lambda와 엔드포인트 사이 약속

- 결정: 호출 Lambda는 슬롯의 항목(nox/sox) 행만 골라 JSON으로 보내고, 응답은 해석하지 않고 슬롯별 파일로 보관한다. 약속은 `contracts/inference-endpoint.md`(E 확인 필요)에 둔다.
- 행을 500개씩 나눠 보낸다. 서버리스 엔드포인트 요청 한도(4MB)·처리 시간 한도(60초) 안에 넉넉히 든다(피처 22개 × 500행 ≈ 150KB).
- 일시 오류(`ThrottlingException`, `ModelNotReadyException`, 콜드 스타트 타임아웃)는 Lambda 안에서 3번까지 재시도. 그래도 실패하면 그 슬롯만 `failed`로 적고 다른 슬롯은 계속한다(spec Edge Cases).
- 저장 Lambda가 필요한 최소 응답 칸만 약속에 둔다: 행 식별(`stack_key`, `item`, `measured_at`), 단계 `stage`(분류 슬롯, 규칙은 추론 코드 안), 설명 `explanation` 목록(선택). 나머지 칸은 `values`(JSON)로 그대로 저장한다. 피처는 이름 붙은 JSON으로 보낸다(순서 어긋남 방지). 세 가지는 2026-11-30 A가 정했다.

## R6. 단계 변경 알림의 멱등성

- 결정: `ml.alert_sent (stack_key, item, measured_at)` 기본 키. 저장 Lambda는 단계가 이전 기준 시각보다 오른 행을 `INSERT … ON CONFLICT DO NOTHING RETURNING`으로 넣고, **새로 들어간 행만** `changed`로 돌려준다. 상태 머신은 `changed`가 있을 때만 SNS로 보낸다.
- 단계 순서: `정상 < 주의 < 경고 < 위험 < 초과`(0~4). 단계 값이 없으면(E 미정, 호출 건너뜀) 비교하지 않는다.
- 결과 행은 `(run 기준 시각, stack_key, item, slot)` 키로 덮어쓴다(늦게 온 정정 반영, FR-016b).
- 예약이 겹쳐 두 실행이 같은 기준 시각을 처리해도 결과는 같고 알림은 한 번이다. 실행 겹침 자체를 막는 잠금은 두지 않는다(30분 주기, 실행 수 분).

## R7. 화면용 DB: 새 스키마 `ml`과 계정 `tms_inference`

- 결정: 마이그레이션 `services/dashboard-load/migrations/009_ml.sql`에 스키마 `ml`, 표 `ml.run`·`ml.prediction`·`ml.explanation`·`ml.alert_sent`, 계정 `tms_inference`(IAM 인증, `ml`에 쓰기·`ref` 읽기)를 둔다. D의 `tms_app`에는 `ml` 읽기만 준다.
- 근거: 마이그레이션은 한 곳(012 `migrate` 명령)에서 순서대로 적용한다. 계정을 따로 두면 추론 Lambda가 `obs`를 바꿀 수 없다.
- `ml.explanation`은 형식(E) 미정이라 `(prediction 키, rank, feature, contribution)`의 일반 형태로 만들고, 틀 단계에서는 비워 둔다.

## R8. 로그 검색 연결

- `tms-log-search`의 `pipeline_log_groups`에 Lambda 로그 그룹 4개, `state_machines`에 `tms-inference`를 더한다. `tms-inference`를 먼저 apply해야 로그 그룹이 있다.
- 로그는 요약 한 줄 JSON(`stage`, `run_id`, `as_of`, 읽은 스냅샷 수, 굴뚝 수, 대상 수, 제외 수, 호출 슬롯, 소요 ms)만. 피처 값·원문은 찍지 않는다.

## R10. PR #61은 지금 main과 맞지 않는다 (머지 전 C 수정 필요)

- 확인(2026-11-30): 현재 main의 `src/` 위에 PR #61 diff를 얹어 그 시험을 돌리면 5개 중 1개(`test_latest_slot_features_match_full_history`) 실패. 22개 피처는 같고 `partial_history_usable`만 다르다(3시간 창 = False, 전체 이력 = True).
- 원인: #61(11-28)은 `INFERENCE_COLUMNS = COLUMNS - 라벨 4개`. 그 뒤 #88·#89가 `COLUMNS`에 `partial_history_usable`을 더했다. 이 칸은 라벨(60분 뒤 값)이 있어야 True가 될 수 있어 추론 시점에는 늘 False이고, 라벨 목록에 없어서 추론 결과에 섞인다.
- 더 큰 질문: `inference_eligible`은 최근 6칸이 모두 관측이어야 True다. 버전 3(partial-history) 모델은 빈칸 있는 행으로도 학습했으므로, 그런 행을 추론에 넣을지는 C·E가 정한다(spec의 "SOx 부분 이력 조건").
- 이 기능의 처리: 피처 Lambda는 #61의 결과 중 `inference_eligible = True`만 보낸다(지금 규칙). 규칙이 바뀌면 #61 쪽만 바뀌고 이 Lambda는 그대로다. #61에는 리뷰 댓글로 알린다(A 승인 뒤 게시).

## R9. 비용

| 자원 | 꺼 둔 동안 | 30분 예약을 켠 뒤 (하루 48회) |
|---|---|---|
| Step Functions Standard | 0 | 약 10단계 × 48 ≈ 480 전이/일 ≈ $0.01/일 |
| Lambda 4개 | 0 | 대부분 "새 데이터 없음"이거나 수십 초. 월 $1 미만 |
| SageMaker 서버리스 | 0 (코드·슬롯 비면 자원 없음) | 슬롯당 호출 1~2회 × 수 초 × 2GB. 슬롯 4개 월 $1~3 예상 |
| S3 `serving/runs/` | 0 | 실행당 수백 KB. 수명 주기 규칙으로 30일 뒤 삭제(원본 버킷 아님) |
| CloudWatch 로그 | 0 | 14일 보존, 하루 수 MB 미만 |
