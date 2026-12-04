# Issue #111 · CatBoost 60분 회귀

| 모델 | 학습 원천 | 목표 |
| --- | --- | --- |
| N6.3-R / N6.4-R | 국내 K-TMS NOx, Snapshot 9090549909684970019 | 직접 / 변화량 |
| S6.3-R / S6.4-R | 대만 CEMS SOx, 기존 S3 입력 채널 | 직접 / 변화량 |

학습 전에 LightGBM 완료 결과와 입력 원천, 분할 기간, 분할별 적격 행 수, Validation/Test 관측 키·정답·현재 비율 해시를 비교한다. 기존 아티팩트의 Train은 행 수를 비교할 수 있다. 대만 원천은 동일 S3 URI를 사용하며 별도 스냅샷 ID가 없다. 회귀 평가 기준과 metrics.json 구조는 기존 LightGBM과 동일하다.

CatBoost 1.2.10 CPU로 모델당 300트리를 학습한다. Validation RMSE가 최소인 트리 수를 선정하고 동점이면 적은 수를 선택한다. 변화량은 현재 비율에 더해 복원한 뒤 pred_ratio_60m으로 저장한다.

SageMaker 제출 스크립트는 기본으로 설정을 출력한다. 승인 후 제출 시 --submit을 사용한다. 결과는 e-ml-training-6/<모델 ID>/output/<실행 ID>/에, 소스는 동일 모델의 input/ 아래 저장한다.
