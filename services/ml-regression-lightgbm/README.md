# Issue #111 · LightGBM 60분 회귀

| 모델 | 입력 및 비교 코호트 | 학습 목표 |
| --- | --- | --- |
| N6.1-R | 국내 K-TMS NOx, N4.1-R | 60분 후 기준대비율 |
| N6.2-R | 국내 K-TMS NOx, N4.1-R | 현재 대비 60분 변화량 |
| S6.1-R | 대만 CEMS SOx, S1-R | 60분 후 기준대비율 |
| S6.2-R | 대만 CEMS SOx, S1-R | 현재 대비 60분 변화량 |

국내는 Athena `tms_silver2.ktms_ml_ready`의 Snapshot `9090549909684970019`과 N4.1-R의 Asia/Seoul 분할·60분 경계 제외를 사용한다. 대만은 `s3://smokestack-tms-raw-952900391026/silver2/tw_cems_ml_ready/`과 S1-R의 Asia/Taipei 24/6/6개월 분할·60분 경계 제외를 사용한다. 기존 코드에서 가져온 계약과 스캔 로직은 `tms_lgbm_reg/`에 포함되어 있다.

기존 순서의 22개 Feature와 `label_ratio_60m`, 회귀 적격성으로 학습한다. 변화량 모델은 예측에 현재 `ratio_pct`를 더해 복원한다. 평가 및 저장 예측의 `pred_ratio_60m`은 정확히 60분 후 기준대비율(%)이며 값 제한을 적용하지 않는다. 급상승은 실제 60분 변화량 +20%p 이상으로 정의한 평가 구간이다. 비교 시 물질·굴뚝·시각 및 실제 Label이 일치하는 행을 사용한다.

LightGBM 4.6.0의 GBDT 회귀를 사용한다. 최대 300트리, 학습률 0.05, 깊이 6, 리프 31, 최소 리프 표본 50, 시드 42, `n_jobs=4`이며 Validation RMSE 기준으로 30라운드 조기 종료한다. Test에는 해당 iteration을 고정 적용한다.

SageMaker SDK 3.x 환경에서 `sagemaker_job.py --model-id N6.1-R --role-arn <실행 Role ARN>`으로 설정을 확인한다. 실제 제출은 승인 후 `--submit`을 추가한다. 기본 인스턴스는 `ml.m5.xlarge` 한 대이며 최대 실행시간은 3,600초다. S3의 `e-ml-training-6/<모델 ID>/input/` 아래에 학습 소스와 드라이버를, `e-ml-training-6/<모델 ID>/output/<실행 ID>/` 아래에 모델 결과를 저장한다.

