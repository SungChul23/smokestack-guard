# V5.0 LightGBM 분류 · #103

| 모델 | 학습 원천 | SPW | S3 출력 하위 경로 |
| --- | --- | --- | --- |
| N5.0-C | 국내 K-TMS 실측 단독, NOx 완전 이력. Athena `tms_silver2.ktms_ml_ready`, Snapshot `9090549909684970019`, 워크그룹 `tms-eda` | 10 | `N5.0-C/<실행 ID>/` |
| S5.0-C | 대만 CEMS 실측 단독, S3-C SOx 부분 이력 정책. `s3://smokestack-tms-raw-952900391026/silver2/tw_cems_ml_ready/` | 5 | `S5.0-C/<실행 ID>/` |

분할과 embargo는 물질별 기준 코드인 [#101 데이터 준비](../ml-training-b/ktms_only/dataset.py)와 [S3-C 데이터 준비](../ml-training-b/v2/dataset.py)를 적용한다. 기존 22개 Feature와 `label_entry_60m`을 사용한다. Validation AP로 최적 iteration을 선정하며 Test에는 검증에서 선정한 iteration과 임계값을 적용한다. 국내와 대만 결과를 직접 비교하려면 동일한 국내 평가 행과 Label로 별도 평가가 필요하다.

제출 환경은 기존 SageMaker SDK 3.x 가상환경이다. 저장소 루트에서 아래처럼 실행한다. `--submit`을 붙이면 제출하며 생략하면 설정을 출력한다.

```powershell
python .\services\ml-training-lightgbm\sagemaker_job.py --model-id N5.0-C --role-arn arn:aws:iam::952900391026:role/service-role/AmazonSageMaker-ExecutionRole-20261104T140492 --instance-type ml.m5.xlarge --max-run 3600
```

SOx는 `--model-id S5.0-C`를 사용한다. 기본 출력 루트는 `s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-5/`다. SageMaker 소스 패키지에는 이 폴더의 실행 파일과 기존 코드에서 재사용하는 파일이 형제 폴더로 포함된다. 아티팩트는 실행별 `model.joblib`, `metrics.json`, `metadata.json`, `evaluation_predictions.parquet`다.

