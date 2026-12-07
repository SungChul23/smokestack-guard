# Issue #115 CO 학습

| 모델 | 패키지 | 이력 | 학습 목표 |
| --- | --- | --- | --- |
| C1-C | classification | 완전 | 60분 내 90% 진입 |
| C2-C | classification | 완전 + 부분 | 60분 내 90% 진입 |
| C1-R | regression-catboost | 완전 | 정확히 60분 뒤 기준대비율 |
| C2-R | regression-lightgbm | 완전 | 정확히 60분 뒤 기준대비율의 변화량 |

각 패키지는 자체 소스와 requirements를 가진다. 국내 실측만 Athena에서 조회하며 같은 SQL, 워크그룹과 고정 Snapshot을 사용한다. 최근 60분의 동일 조회 결과 재사용을 요청한다. 실제 재사용 여부는 Athena가 결정한다.

- 테이블과 Snapshot은 tms_silver2.ktms_ml_ready / 1581591600093475885다. item_code=co, data_source=ktms로 제한한다.
- KST Train 11/11 이상~11/26 미만, Validation 11/26 이상~12/02 미만, Test 12/02 이상~12/06 미만이다. 각 구간의 마지막 60분은 예측 기준 시점에서 제외한다. 미래 라벨의 검증에 그 시각의 실제 관측은 사용한다.
- C 파이프라인의 자동 갱신 범위는 KST 기준 종료된 최근 2일이다. 이 학습은 12/07 기준 D-2인 12/05까지 고정했다. 조회 전에 확인한 Snapshot의 마지막 CO 관측은 12/06 23:30이다.
- 30분 슬롯은 굴뚝·물질별로 검증한다. 수집 공백을 보간하지 않는다. C2-C는 부분 플래그 외에 현재·직전 관측, 저장 lag의 실측 일치, 기준치 안정성, 확정 라벨과 NaN 원인을 검증한다.
- 분류는 scale_pos_weight=5, 전체 300트리 학습 후 Validation AP가 최대인 트리 수를 선택하고 Validation F2 임계값을 적용한다. 회귀는 Validation RMSE를 사용하며 C2-R은 현재값을 더한 뒤 평가한다.
- 사건은 연속 30분 관측의 90% 미만→이상 전이이며, 동일 기준치에서만 센다. 최초 관측 진입은 분할 안에서 굴뚝별 첫 사건으로 집계한다. 60분 전 완전한 6슬롯에 초과 이력이 없는 사건도 별도 집계한다. 오경보 묶음은 같은 굴뚝의 연속 경보가 전부 음성인 경우이며, 일평균 분모는 분할의 달력 일수다.

## 실행

각 패키지의 sagemaker_job.py에 --model-id와 --role-arn을 전달한다. 기본 인스턴스는 ml.m5.xlarge이며 기본 실행 제한은 3600초다. 인자 확인은 기본 review_only 모드에서 가능하다. 승인 후 --submit을 붙이면 제출한다. S3 경로는 e-ml-training-7/CO/<모델 ID> 아래에서 실행별로 분리하며 model.joblib, metadata.json, metrics.json을 저장한다.

두 분류 모델의 로컬 결과를 비교하려면 classification/compare.py에 C1-C와 C2-C 결과 디렉터리를 순서대로 넘긴다. 공통 완전 이력과 전체 모집단의 키·라벨 해시가 일치할 때 각 모델의 고정 Validation 임계값에 따른 공통 행 지표, 전체 탐지·커버리지 지표, 부분 이력 지표를 출력한다.

