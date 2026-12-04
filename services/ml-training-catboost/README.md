# V5.1 CatBoost 분류 · #103

| 모델 | 학습 원천 | SPW | S3 출력 하위 경로 |
| --- | --- | --- | --- |
| N5.1-C | 국내 K-TMS 실측 단독, NOx 완전 이력. Athena `tms_silver2.ktms_ml_ready`, Snapshot `9090549909684970019`, 워크그룹 `tms-eda` | 10 | `N5.1-C/<실행 ID>/` |
| S5.1-C | 대만 CEMS 실측 단독, S3-C SOx 부분 이력 정책. `s3://smokestack-tms-raw-952900391026/silver2/tw_cems_ml_ready/` | 5 | `S5.1-C/<실행 ID>/` |

분할과 embargo는 물질별 기준 코드인 [#101 데이터 준비](../ml-training-b/ktms_only/dataset.py)와 [S3-C 데이터 준비](../ml-training-b/v2/dataset.py)를 적용한다. 기존 22개 Feature와 `label_entry_60m`을 사용한다. Validation의 비가중 CatBoost PRAUC로 최적 iteration을 선정하며 Test에는 선택된 트리와 임계값을 적용한다. 보고용 AP는 scikit-learn으로 계산한다. 국내와 대만 결과를 직접 비교하려면 동일한 국내 평가 행과 Label로 별도 평가가 필요하다.

제출 환경은 기존 SageMaker SDK 3.x 가상환경이다. 저장소 루트에서 아래처럼 실행한다. `--submit`을 붙이면 제출하며 생략하면 설정을 출력한다.

```powershell
python .\services\ml-training-catboost\sagemaker_job.py --model-id N5.1-C --output-s3-uri s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-5/CatBoost/ --role-arn arn:aws:iam::952900391026:role/service-role/AmazonSageMaker-ExecutionRole-20261104T140492 --instance-type ml.m5.xlarge --max-run 3600
```

SOx는 `--model-id S5.1-C`를 사용한다. 기본 출력 루트는 `s3://sagemaker-ap-northeast-2-952900391026/e-ml-training-5/CatBoost/`다. SageMaker에는 최상위 train_entrypoint.py, requirements.txt, tms_catboost/를 포함한 단일 소스 아카이브를 전달한다. 국내·대만 데이터 준비와 공통 로직은 tms_catboost 패키지 안에서 가져온다. 아티팩트는 실행별 `model.joblib`, `metrics.json`, `metadata.json`, `evaluation_predictions.parquet`다.

## 모델 다운로드와 국내 평가

`download_model.py --model-id N5.1-C` 또는 `--model-id S5.1-C`로 신규 S3 경로에서 가장 최근에 완료된 학습 결과를 내려받는다. 특정 실행은 `--job-name`으로 지정한다. 로컬에서는 `C:\Users\NT551_11TH\Desktop\tms-test\version5\CatBoost\<모델 ID>\<Job 이름>\`에 압축을 풀며, 같은 Job 디렉터리가 있으면 오류로 종료한다.

기존 국내 실측 비교의 `catboost-nox`, `catboost-sox` 모드는 이 로컬 모델 경로를 탐색한다. 모델이 여러 개면 자동으로 하나를 선택하지 않는다. SageMaker 소스 패키지의 최상위 `requirements.txt`에서 `catboost==1.2.10`을 설치한다.
