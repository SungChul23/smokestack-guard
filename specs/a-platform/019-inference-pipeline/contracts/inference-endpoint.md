# Contract: 호출 Lambda ↔ 추론 엔드포인트 (A ↔ E)

요청·응답 모양은 **E의 추론 코드(PR #100, `services/ml-inference/inference.py`)를 기준**으로 한다(2026-12-01 개정). 추론 코드의 내용 — 모델 불러오기, 예측, 설명 — 은 E가 정한다. 최종 단계 판정은 파이프라인의 판정 단계(`rules.json`)가 한다.

**정한 것**

1. 피처는 이름 붙은 22개로 보낸다(순서 어긋남 방지). 값이 없으면 `null`.
2. 추론 코드는 확률·예측값·설명을 돌려준다. 모델별 저장 임계값으로 생성한 `entry_pred_60m`은 판정 v2의 AI 경고에 사용한다. 단계 우선순위는 `rules.json`이 정한다.
3. 설명(SHAP)은 `shap.top3`로 받아 `ml.explanation`에 저장한다. 화면 문구 매핑은 A·D가 한다. **분류 기여도 단위는 log-odds**다(확률 %가 아님).
4. SOx 분류만 부분 이력 행을 받는다(회의 결정). 부분 이력 행은 `history` 증빙을 붙여 완전 이력 행과 **따로 묶어** 보낸다.

## 1. 배포 방식

| 항목 | 값 |
|---|---|
| 컨테이너 | `sagemaker-scikit-learn:1.9-0`(학습과 같음)에 xgboost 3.4.1을 미리 넣은 우리 ECR 이미지 `tms-inference-serving` (서버리스는 켜질 때 설치할 수 없음, research R16) |
| 모델 파일 | 각 슬롯의 `model.tar.gz` (`model.joblib`, `metadata.json`, `metrics.json`) → `/opt/ml/model/` |
| 추론 코드 | `s3://smokestack-tms-inference-952900391026/code/<버전>/sourcedir.tar.gz` |
| 묶음 안 | 맨 위에 `inference.py`, `requirements.txt` (`xgboost==3.4.1`만 또는 비움. 버전을 고정한 다른 라이브러리를 넣으면 켜질 때 다시 설치하려 함) |
| 환경 변수 | `SAGEMAKER_SUBMIT_DIRECTORY`, `SAGEMAKER_PROGRAM=inference.py` (Terraform). `EXPECTED_MODEL_ID`(선택, E 코드가 검사) |
| 공유 | **4개 슬롯이 같은 코드**. 모델 ID·작업(분류/회귀)·물질·피처 순서·임계값은 각 `model.tar.gz`의 JSON에서 읽는다 |
| 버전 | 고칠 때는 새 `<버전>/`에 올린다. 덮어쓰지 않는다 |

## 2. 요청 (파이프라인 → 엔드포인트)

`ContentType: application/json`, 한 번에 최대 500행. 맨 위에는 `rows`만(선택 `model_id`).

```json
{
  "rows": [
    {
      "stack_key": "강원도|㈜KCC 문막공장|1",
      "item": "nox",
      "as_of": "2026-12-01T09:30:00+09:00",
      "feature_valid": true,
      "inference_eligible": true,
      "features": {"ratio_pct": 72.4, "headroom_pct": 17.6, "ratio_lag_30m": 70.1, "…": "…", "day_of_week": 0}
    }
  ]
}
```

| 규칙 | 내용 |
|---|---|
| 보내는 행 | 슬롯 항목(nox/sox)과 같고 `inference_eligible = true`인 행 |
| 분류 슬롯 | 현재 `ratio_pct < 90` 행만 (모델이 90% 미만에서 학습, E 코드는 섞이면 묶음 전체 거부) |
| `as_of` | 기준 시각 KST에 `+09:00`. 응답에서 그대로 돌아온다 |
| `features` | PR #61 결과의 22개 칸 이름 그대로: `ratio_pct`, `headroom_pct`, `ratio_lag_30m`·`60m`·`90m`·`120m`·`150m`, `ratio_diff_30m`, `ratio_diff_60m`, `ratio_acceleration`, `ratio_rolling_mean_1h`, `ratio_rolling_mean_3h`, `ratio_rolling_std_3h`, `ratio_rolling_max_3h`, `ratio_range_3h`, `ratio_slope_3h`, `rise_count_3h`, `hour_sin`, `hour_cos`, `month_sin`, `month_cos`, `day_of_week` |

### SOx 분류 부분 이력 행 (`sox_clf`에만, 따로 묶음)

```json
{
  "stack_key": "…", "item": "sox", "as_of": "2026-12-01T09:30:00+09:00",
  "feature_valid": false, "inference_eligible": false,
  "features": {"…": "…", "ratio_lag_90m": null},
  "history": [
    {"as_of": "2026-12-01T09:30:00+09:00", "ratio_pct": 60.0, "measure_value": 30.0, "standard_value": 50.0, "status": "ok", "unit": "ppm"},
    {"as_of": "2026-12-01T09:00:00+09:00", "…": "…"},
    {"as_of": "2026-12-01T08:30:00+09:00", "…": "…"},
    null,
    {"as_of": "2026-12-01T07:30:00+09:00", "…": "…"},
    {"as_of": "2026-12-01T07:00:00+09:00", "…": "…"}
  ]
}
```

- 보내는 조건: SOx · 6칸 미달 · 현재·30분 전 관측 ok · 현재 비율 < 90 · 관측 칸 기준치 같음. 조건을 충족하지 않으면 부분 이력 추론을 생략한다. 현재 관측이 유효하면 실측 기준으로 판정한다.
- `history` 순서: 현재, -30, -60, -90, -120, -150분. ok가 아니거나 없는 칸은 `null`(피처 lag도 null). `unit`은 K-TMS Silver에 칼럼이 없어 학습과 같이 `ppm`.
- `ratio_pct`는 피처와 같은 계산(Silver `ratio × 100`)이라 E 검사(lag와 정확히 같은지)를 통과한다.

## 3. 응답 (엔드포인트 → 파이프라인)

```json
{
  "predictions": [
    {
      "stack_key": "…", "item": "sox", "as_of": "2026-12-01T09:30:00+09:00",
      "model_id": "S3-C", "model_version": null,
      "entry_prob_60m": 0.4213, "entry_pred_60m": 1, "threshold": 0.3183,
      "history_cohort": "complete",
      "shap": {
        "status": "available", "contribution_unit": "log_odds", "base_value": -1.91, "raw_margin": -0.32,
        "top3": [{"feature": "ratio_pct", "value": 86.2, "value_unit": "%", "contribution": 0.94}, "…"]
      }
    }
  ]
}
```

| 칸 | 파이프라인이 쓰는 곳 |
|---|---|
| `stack_key`, `item`, `as_of` | 요청 행과 짝 맞춤(같은 수, 같은 키). `as_of` → `measured_at`으로 되돌려 저장 |
| `model_id` (행마다) | 모든 행이 같아야 함. `ml.prediction.model_id`, 판정의 모델 버전 |
| `entry_prob_60m` (분류) | 판정 규칙 `prob_gte`·`prob_lt` |
| `pred_ratio_60m` (회귀) | 판정 규칙 `pred_gte`·`pred_lt` |
| `history_cohort` | `ml.prediction.history_cohort` (complete · partial) |
| `shap.status`·`contribution_unit`·`base_value`·`raw_margin` | `ml.prediction` 같은 이름 칸 |
| `shap.top3[]` | `ml.explanation` 순위 1~3 (`feature`, `value`, `value_unit`, `contribution`) |
| `entry_pred_60m` | 모델별 임계값을 적용한 **정수** 0·1(JSON `0`·`1`). 1이면 판정 v2에서 AI 경고 조건에 해당. 결과가 없으면 null. `true`·`1.0` 같은 다른 형은 판정이 null로 보아 AI 경고가 켜지지 않는다 |
| `threshold`, `model_version` | `ml.prediction.values`에 보관 |

- 요청과 응답의 행이 다르거나 `model_id`가 없거나 여러 개면 그 묶음을 실패로 적는다. 판정은 그 슬롯 결과 없이 한다.
- SHAP을 지원하지 않는 모델(RandomForest 등)은 `shap.status = unsupported_model`, `top3 = []`.

## 4. 확인·제안 (PR #100 리뷰)

1. `requirements.txt`는 `xgboost==3.4.1`만으로 먼저 실험(서빙 이미지에 sklearn·numpy·pandas가 있음, 다시 고정하면 콜드 스타트·호환성 부담)
2. ok가 아닌 중간 칸(점검·미수신)을 `history`에서 null로 보내도 되는지
3. 묶음 전체 거부 대신 행 단위 거부(급하지 않음)
4. 운영 모델(슬롯)과 `rules.json` 모델 규칙(확률 임계값, 회귀 구간, 순서)
