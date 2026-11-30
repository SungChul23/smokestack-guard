# Contract: 호출 Lambda ↔ 추론 엔드포인트 (A ↔ E)

이 문서는 파이프라인이 엔드포인트에 **무엇을 보내고 무엇을 기대하는지**만 정한다. 추론 코드(`inference.py`)의 내용 — 모델 불러오기, 예측, 설명 — 은 E가 정한다.

**정한 것 (2026-11-30, A)**

1. 피처는 이름 붙은 JSON으로 보낸다(순서 어긋남 방지).
2. **추론 코드는 숫자만 돌려준다**: 분류는 확률, 회귀는 예측값, 그리고 설명. 임계값 적용·단계(정상·주의·경고…) 판정은 파이프라인의 판정 단계(규칙 파일)가 한 곳에서 한다. 규칙 파일의 내용(임계값, 구간, 순서)은 E가 정한다([data-model §3](../data-model.md)). — 개정 전에는 단계를 추론 코드가 정하기로 했으나, 모델에 가지 않은 굴뚝(데이터 부족)과 현재 값 초과도 판정해야 해서 바꿨다(research R0·R11).
3. 설명은 `explanation` 목록으로 받고, 화면 문구 매핑은 A·D가 한다.

## 1. 배포 방식

| 항목 | 값 |
|---|---|
| 컨테이너 | `sagemaker-scikit-learn:1.9-0` (학습과 같음) |
| 모델 파일 | 각 슬롯의 `model.tar.gz` (학습 결과 그대로: `model.joblib`, `metadata.json`, `metrics.json`) → `/opt/ml/model/` |
| 추론 코드 | `s3://smokestack-tms-inference-952900391026/code/<버전>/sourcedir.tar.gz` |
| 묶음 안 | 맨 위에 `inference.py`, `requirements.txt` (`xgboost==3.4.1` 등) |
| 환경 변수 | `SAGEMAKER_SUBMIT_DIRECTORY`, `SAGEMAKER_PROGRAM=inference.py` (Terraform이 넣음) |
| 공유 | **4개 슬롯이 같은 코드**를 쓴다. 피처 순서·모델 ID는 각 `model.tar.gz`의 JSON에서 읽기를 권장 |
| 버전 | 고칠 때는 새 `<버전>/`에 올린다. 같은 위치에 덮어쓰지 않는다 |

## 2. 요청 (파이프라인 → 엔드포인트)

`ContentType: application/json`, 한 번에 최대 500행.

```json
{
  "slot": "nox_clf",
  "as_of": "2026-11-30T14:30:00",
  "rows": [
    {
      "stack_key": "강원도|㈜KCC 문막공장|1",
      "item": "nox",
      "measured_at": "2026-11-30T14:30:00",
      "features": {
        "ratio_pct": 72.4, "headroom_pct": 17.6,
        "ratio_lag_30m": 70.1, "...": "...",
        "day_of_week": 0
      }
    }
  ]
}
```

- `features`는 PR #61 결과의 22개 칸을 **이름으로** 넣는다. 칸 목록: `ratio_pct`, `headroom_pct`, `ratio_lag_30m`·`60m`·`90m`·`120m`·`150m`, `ratio_diff_30m`, `ratio_diff_60m`, `ratio_acceleration`, `ratio_rolling_mean_1h`, `ratio_rolling_mean_3h`, `ratio_rolling_std_3h`, `ratio_rolling_max_3h`, `ratio_range_3h`, `ratio_slope_3h`, `rise_count_3h`, `hour_sin`, `hour_cos`, `month_sin`, `month_cos`, `day_of_week`.
- 값이 없으면 `null`(모델 설정 `missing = nan`).
- 추론 조건(`inference_eligible`)을 만족하는 행만, 슬롯 항목과 같은 `item`의 행만 보낸다. 나머지 행은 판정 단계가 "판단 보류"로 처리한다.

## 3. 응답 (엔드포인트 → 파이프라인)

`ContentType: application/json`

```json
{
  "model_id": "N3-C",
  "predictions": [
    {
      "stack_key": "강원도|㈜KCC 문막공장|1",
      "item": "nox",
      "measured_at": "2026-11-30T14:30:00",
      "entry_prob_60m": 0.31,
      "explanation": [
        {"feature": "ratio_slope_3h", "contribution": 0.12, "value": 3.4},
        {"feature": "ratio_diff_30m", "contribution": 0.08, "value": 9.1}
      ]
    }
  ]
}
```

| 칸 | 필수 | 파이프라인이 쓰는 곳 |
|---|---|---|
| `model_id` | 예 | 판정·예측의 모델 버전 |
| `predictions[].stack_key`, `item`, `measured_at` | 예 | 요청 행과 짝 맞춤 |
| `predictions[].entry_prob_60m` | 분류 슬롯은 예 | 판정 규칙 `prob_gte`·`prob_lt` (0~1) |
| `predictions[].pred_ratio_60m` | 회귀 슬롯은 예 | 판정 규칙 `pred_gte`·`pred_lt` (60분 뒤 기준 대비 %) |
| `predictions[].explanation` | 아니오 | `[{feature, contribution, value}]` 기여도 큰 순. `ml.explanation`에 저장. `feature`는 피처 칼럼 이름 그대로 |
| 그 밖의 칸 | 아니오 | `ml.prediction.values`에 그대로 보관. **단계·경고 여부 같은 칸을 넣어도 판정에는 쓰지 않는다**(넣지 않기를 권장) |

- 요청 행 수와 응답 행 수가 다르면 그 슬롯을 `failed`로 적고, 판정은 그 슬롯 결과 없이 한다.
- 파이프라인은 확률·예측값을 다시 계산하지 않는다.

## 4. E에게 확인할 것

1. 위 요청·응답 모양으로 작성 가능한지(분류 `entry_prob_60m`, 회귀 `pred_ratio_60m`, `explanation`)
2. 판정 규칙의 모델 부분: 분류 확률 임계값(metrics.json 후보 F2·오경보 1%·재현율 50% 중 무엇), 회귀 예측값 구간, 분류·회귀가 엇갈릴 때 무엇을 먼저 볼지 → `rules.json`에 PR로
3. 부분 이력 행(최근 6칸 중 빈칸 있음)을 추론 대상에 넣을지 — 지금은 넣지 않고 "판단 보류(데이터 부족)"로 판정한다(research R10)
