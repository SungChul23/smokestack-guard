# E파트 SageMaker 공통 추론 — Issue #98

코드 경로: `services/ml-inference/inference.py`. `model_fn` → `input_fn` → `predict_fn` → `output_fn`.
학습·AWS 호출·배포 기능은 없다. 분류/회귀 병합은 A파트 Lambda가 담당한다.

## 모델 패키징

기존 model.tar.gz를 변경하지 않는다. 압축 해제된 모델 디렉터리에서 **유일한** model.joblib과 같은 폴더의 metadata.json, metrics.json을 찾는다(루트/중첩 저장 지원). 신뢰한 joblib만 로딩한다. 모델 ID, task/물질, metadata 및 모델 내부 22개 Feature 순서, 저장된 XGBoost 버전을 검사한다. `EXPECTED_MODEL_ID`는 선택적 배포 검증 환경변수다. 운영 모델 ID/S3 경로는 하드코딩하지 않는다. model_version 미기록 모델은 null로 응답하며 experiment_id를 버전으로 추측하지 않는다.

분류 임계값:
- N2-C/A 계열: metadata.classification_threshold, metrics.validation.threshold.
- N3-C/S3-C: metadata.validation_points.f2, metrics.validation.all.threshold.
- 존재하는 값 간 불일치·누락은 실패. Test 결과나 보조 Recall/FPR 임계값으로 대체하지 않는다. Validation 확정값을 그대로 사용한다.

## A파트 요청 계약

Content-Type/Accept: `application/json`. 배치 `rows` 각 행은 아래 구조다.
```json
{
  "model_id": "배포 모델 ID (선택)",
  "rows": [{
    "stack_key": "지역|사업장|굴뚝",
    "item": "nox",
    "as_of": "2026-11-30T12:30:00+09:00",
    "feature_valid": true,
    "inference_eligible": true,
    "features": {
      "ratio_pct": 80, "headroom_pct": 10,
      "ratio_lag_30m": 79, "ratio_lag_60m": 78, "ratio_lag_90m": 77,
      "ratio_lag_120m": 76, "ratio_lag_150m": 75,
      "ratio_diff_30m": 1, "ratio_diff_60m": 2, "ratio_acceleration": 0,
      "ratio_rolling_mean_1h": 79.5, "ratio_rolling_mean_3h": 77.5,
      "ratio_rolling_std_3h": 1.8708286934, "ratio_rolling_max_3h": 80,
      "ratio_range_3h": 5, "ratio_slope_3h": 1, "rise_count_3h": 5,
      "hour_sin": 0, "hour_cos": -1, "month_sin": -0.5,
      "month_cos": 0.8660254038, "day_of_week": 0
    }
  }]
}
```
위 값은 **전송 형식 예시**이며 Feature 생성 기준이나 실측 결과가 아니다. 실제 값은 C파트 변환 결과를 변경 없이 전달한다. JSON 키 순서는 무관하며 저장된 Feature 순서로 정렬한다. 22개 키 누락/추가, bool/문자/Inf/JSON NaN, 중복 관측 키, 잘못된 시각/물질, 요청 모델 ID 불일치는 예외로 거부한다. as_of는 시간대 포함 정확한 00/30분 관측시각이다. Label·학습 적격 플래그·출처는 Feature에 넣지 않는다. 현재 음수·극단값을 임의 클리핑하지 않는다. 분류는 현재 ratio_pct<90에서 미래 **30분 또는 60분** 90% 진입을 예측한다. 회귀는 +60분 비율이다.

## 완전 이력 / SOx 부분 이력

[PR #61](https://github.com/SungChul23/smokestack-guard/pull/61)의 `to_inference_features`는 현재 포함 6슬롯과 과거 150분 기준치 불변을 확인하며 `inference_eligible`를 반환한다. A가 stack_code→stack_key, item_code→item, measured_at→as_of를 연결하고 Feature를 features 객체로 묶는다. NOx와 완전 이력 SOx는 feature_valid=True, inference_eligible=True 및 22개 유한값을 요구한다. 이 플래그는 C/A의 품질 검사를 신뢰한 증빙이며 22개 숫자만으로 실제 관측 연속성을 재구성하지 않는다. status/unit 필터와 신규 관측·중복 실행 검사는 A/C 책임이다.

부분 이력은 **SOx 분류이며 저장 metadata.candidate=partial-history-tw-v2인 XGBoost 모델**에만 허용한다. ID만으로 NaN 지원을 추측하지 않는다. feature_valid=False, inference_eligible=False로 전달한다(PR #61 완전 이력 판정을 True로 덮어쓰지 않는다). 기존 22개 키를 모두 보내고 실제 누락값만 JSON null→NaN으로 보존한다.

각 부분 행에는 `history` 배열 6개를 추가한다. 순서는 **현재, -30, -60, -90, -120, -150분**이다. 누락 슬롯은 null, 관측 슬롯은 아래 필드를 모두 갖는다.
```json
{"as_of":"2026-11-30T12:30:00+09:00","ratio_pct":80,"measure_value":40,"standard_value":50,"status":"ok","unit":"ppm"}
```
현재와 -30분은 반드시 존재하고 수치가 유한하며 기준치는 양수여야 한다. -60..-150분의 실제 누락만 허용한다. 관측된 과거 슬롯은 status=ok/unit=ppm, 같은 기준치, 해당 lag/현재 Feature와 같은 ratio여야 한다. 기준치 변경·품질 불명확은 거부한다. 누락 슬롯 lag는 null이어야 하며 임의 채움은 거부한다. 최소 Feature(BASE_FEATURES)는 유한값 필수다. diff60/acceleration의 null은 -60분 누락일 때만, 3시간 통계 null은 과거 이력 부족일 때만 허용한다. 보간·0 대체·Feature 재계산은 하지 않는다.

**A 연동 필요:** PR #61은 history 증빙을 반환하지 않으므로 A가 정규화 Silver의 최근 관측에서 제공해야 한다. 현재 코드가 추론 시 미래 +30/+60 데이터나 Label을 요구하는 일은 없다. 학습용 미래 기준치/Label 검사와 실시간 과거 품질 검사는 의도적으로 구분한다. 증빙 미제공 시 부분 행은 예측하지 않는다. 다른 candidate 표기의 후속 모델은 NaN 계약 확인 전 fail-closed이다.

## 응답 / SHAP

응답은 `{"predictions":[...]}`. 각 행은 stack_key/item/as_of/model_id/model_version/history_cohort와 다음을 포함한다.
- 분류: entry_prob_60m, entry_pred_60m, threshold.
- 회귀: pred_ratio_60m.
- shap: status, contribution_unit, base_value, raw_margin, top3 배열(feature/value/value_unit/contribution).

XGBoost native `pred_contribs=True`의 정확한 TreeSHAP을 배치 계산하며 bias를 제외한 절댓값 상위 3개를 원래 부호로 반환한다. null 입력값은 응답에서도 null이다. **분류 SHAP은 확률 변화가 아니라 log-odds 기여도**다. 회귀는 identity-link objective이면 ratio_pct 단위, 그 외 raw_margin으로 명시한다. 전체 기여도 합+bias가 raw_margin이며 상위 3개만의 합은 전체값이 아니다. ratio_slope_3h 값 단위는 생성 코드와 별도 확정 전 feature_native로 표시한다. RF 등 get_booster 없는 회귀 모델의 predict는 지원하나 SHAP은 unsupported_model/빈 top3로 명시한다. RF SHAP 방식은 미확정이며 값을 만들지 않는다.

## 의존성·미확정 사항

requirements.txt는 `xgboost==3.4.1`만 명시한다. 서버리스 콜드 스타트 시 중복 설치를 줄이기 위해 numpy·pandas·scipy·scikit-learn·joblib은 SageMaker 기본 서빙 이미지(`sagemaker-scikit-learn:1.9-0`)의 환경을 우선 활용한다. 이 패키지들은 추론 및 모델 로딩에 여전히 필요하며, 설치 생략이 의존성 제거를 뜻하지는 않는다. native SHAP을 사용하므로 shap 패키지와 학습용 Arrow/Athena/SageMaker SDK는 추가하지 않는다.

XGBoost 3.4.1 및 저장 모델과의 버전 일치 검사 정책은 유지한다. 기존 학습 환경은 Python>=3.12 기준이며, 실제 서빙 이미지의 Python·wheel·공유 라이브러리 및 기본 패키지의 버전·직렬화 호환성은 아직 확인되지 않았다. A파트에서 실제 모델 로딩·예측·SHAP 및 서버리스 콜드 스타트 시간을 검증한 뒤 환경을 확정한다. 필요 시 XGBoost를 사전 설치한 ECR 이미지 사용을 검토한다. 이번 문서 변경으로 설치·배포 또는 호환성 검증이 완료된 것은 아니다.

운영 모델/회귀 단계 매핑, 최대 배치·payload/시간 한계, HTTP 오류 코드 매핑은 별도 확정한다. 현재 잘못된 배치는 예외로 전체 거부한다. 상세 JSON과 history 전달 연결은 A와 통합 확인이 필요하다. [Issue #98](https://github.com/SungChul23/smokestack-guard/issues/98).

이번 변경은 문법 검사만 수행한다. 기존 test_inference.py는 1단계 골격의 이전 입력 fixture이며 새 필수 적격성/SHAP 계약 검증 완료를 의미하지 않는다. 실제 저장 모델의 SHAP·컨테이너 동작은 미검증이다.
