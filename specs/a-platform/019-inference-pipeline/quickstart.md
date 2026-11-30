# Quickstart: 추론 파이프라인 틀

순서: 로컬 시험 → ① DB 마이그레이션 → ② `tms-inference` apply(모델 없음) → ③ 수동 실행 → ④ `tms-log-search` apply → ⑤ 피처 대조. 추론 코드가 오면 §6.

## 0. 로컬 시험 (WSL)

```bash
cd services/tms-inference
.venv/bin/python -m pytest -q     # 확인·호출·저장 규칙(가짜 S3·가짜 응답), 피처는 PR #61 브랜치 코드 필요
```

## 1. DB 마이그레이션 (WSL, 베스천 터널)

```bash
cd services/dashboard-load
.venv/bin/python run_dashboard_load.py migrate --dry-run   # 009_ml.sql만 새로 적용되는지
.venv/bin/python run_dashboard_load.py migrate
```

기대: 스키마 `ml`, 표 4개, 계정 `tms_inference`.

## 2. 스택 적용 (PowerShell, 모델·코드 없음)

```powershell
cd infra\stacks\tms-inference
terraform init
terraform plan     # SageMaker 자원 0개, Lambda 4, 상태 머신 1, 예약 1(DISABLED), SNS 1, 알람 1
terraform apply
```

기대(spec SC-004): plan에 `aws_sagemaker_*`가 없다.

## 3. 수동 실행

```bash
aws stepfunctions start-execution --state-machine-arn <출력 state_machine_arn> --input '{"force": true}'
```

기대(SC-001):

| 단계 | 결과 |
|---|---|
| precheck | `force`라 진행 |
| features | `serving/runs/<run_id>/features.parquet` 생성, 대상·제외 수 |
| invoke | `skipped_no_model` |
| save | `ml.run` 1행 (`result = skipped_no_model`), 알림 없음 |
| commit | `serving/state/latest.json` 갱신 |

같은 입력으로 한 번 더 실행해 `ml.prediction` 행 수와 알림이 늘지 않는지 본다(SC-006). `force` 없이 실행하면 "새 데이터 없음"으로 1분 안에 끝나야 한다(SC-002, 수집 원천이 빈 응답인 동안).

## 4. 로그 검색 연결 (PowerShell)

```powershell
cd infra\stacks\tms-log-search
terraform plan     # 구독 필터 4개 추가, 상태 머신 규칙 패턴 변경
terraform apply
```

§3을 다시 실행하고 5분 뒤 Dashboards에서 `tms-inference-*` 로그와 실행 결과를 확인한다(SC-005).

## 5. 피처 대조 (Athena)

같은 기준 시각에 대해 `features.parquet`와 `tms_silver2.ktms_ml_ready`의 22개 칸을 굴뚝 10개 이상 비교한다(SC-003). 쿼리는 구현 때 `services/tms-inference/README.md`에 둔다. 학습 테이블은 매일 03:00에 최근 2일을 계산하므로, 전날 기준 시각으로 비교한다.

## 6. 후속: 추론 코드가 오면 (범위 밖, 순서만)

1. E의 `inference.py`·`requirements.txt`를 묶어 `serving/code/v1/sourcedir.tar.gz`로 올린다.
2. `inference_code_uri`와 시험할 슬롯 경로를 채워 plan(슬롯 수만큼 모델·설정·엔드포인트·로그 그룹) → apply.
3. 엔드포인트를 직접 한 번 호출해 콜드 스타트 시간·응답 형식을 확인한다(`contracts/inference-endpoint.md`).
4. §3 수동 실행 → `ml.prediction` 행 확인.
5. 엔드포인트 로그 그룹을 `tms-log-search`에 더한다.
6. 예약을 켠다: `schedule_enabled = true`.

되돌리기: 슬롯이나 `inference_code_uri`를 비우고 apply하면 SageMaker 자원이 없어진다. 결과 표와 파일은 남는다.
