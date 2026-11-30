# Contract: 호출 Lambda ↔ 추론 엔드포인트 (A ↔ E)

이 문서는 파이프라인이 엔드포인트에 **무엇을 보내고 무엇을 기대하는지**만 정한다. 추론 코드(`inference.py`)의 내용 — 모델 불러오기, 예측, 임계값, 단계 규칙, 설명 — 은 E가 정한다.

**정한 것 (2026-11-30, A)**: ① 피처는 이름 붙은 JSON으로 보낸다. ② 단계(`stage`)는 추론 코드가 정해 응답에 넣는다(파이프라인은 비교·알림만). ③ 설명은 `explanation` 목록으로 받고, 화면용 이름 매핑은 우리(A·D) 쪽에서 한다. E가 다른 모양을 원하면 이 문서를 고친다.

## 1. 배포 방식

| 항목 | 값 |
|---|---|
| 컨테이너 | `sagemaker-scikit-learn:1.9-0` (학습과 같음) |
| 모델 파일 | 각 슬롯의 `model.tar.gz` (학습 결과 그대로: `model.joblib`, `metadata.json`, `metrics.json`) → `/opt/ml/model/` |
| 추론 코드 | `s3://sagemaker-ap-northeast-2-952900391026/serving/code/<버전>/sourcedir.tar.gz` |
| 묶음 안 | 맨 위에 `inference.py`, `requirements.txt` (`xgboost==3.4.1` 등) |
| 환경 변수 | `SAGEMAKER_SUBMIT_DIRECTORY`, `SAGEMAKER_PROGRAM=inference.py` (Terraform이 넣음) |
| 공유 | **4개 슬롯이 같은 코드**를 쓴다. 피처 순서·임계값·모델 ID는 각 `model.tar.gz`의 JSON에서 읽기를 권장 |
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
        "ratio_pct": 72.4, "headroom_pct": 27.6,
        "ratio_lag_30m": 70.1, "...": "...",
        "day_of_week": 0
      }
    }
  ]
}
```

- `features`는 PR #61 결과의 22개 칸을 **이름으로** 넣는다(순서에 기대지 않음). 칸 목록: `ratio_pct`, `headroom_pct`, `ratio_lag_30m`·`60m`·`90m`·`120m`·`150m`, `ratio_diff_30m`, `ratio_diff_60m`, `ratio_acceleration`, `ratio_rolling_mean_1h`, `ratio_rolling_mean_3h`, `ratio_rolling_std_3h`, `ratio_rolling_max_3h`, `ratio_range_3h`, `ratio_slope_3h`, `rise_count_3h`, `hour_sin`, `hour_cos`, `month_sin`, `month_cos`, `day_of_week`.
- 값이 없으면 `null`(모델 설정 `missing = nan`).
- `inference_eligible = false`인 행은 보내지 않는다.
- 슬롯 항목과 같은 `item`의 행만 보낸다.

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
      "stage": "주의",
      "...": "E가 정하는 칸 (예: entry_prob_60m, entry_pred_60m, pred_ratio_60m, shap_top3)"
    }
  ]
}
```

| 칸 | 필수 | 파이프라인이 쓰는 곳 |
|---|---|---|
| `model_id` | 예 | `ml.run.slots`, `ml.prediction.model_id` |
| `predictions[].stack_key`, `item`, `measured_at` | 예 | 요청 행과 짝 맞춤, `ml.prediction` 키 |
| `predictions[].stage` | 예(분류 슬롯) | 정상·주의·경고·위험·초과 중 하나. 단계 규칙은 추론 코드 안에 둔다. 단계 변경 알림에 쓴다 |
| 그 밖의 칸 | 아니오 | `ml.prediction.values`(jsonb)에 그대로 저장 |
| `predictions[].explanation` | 아니오 | `[{feature, contribution, value}]` 기여도 큰 순. `ml.explanation`에 순서대로 저장. `feature`는 피처 칼럼 이름 그대로(화면 문구 매핑은 A·D) |

- 요청 행 수와 응답 행 수가 다르면 그 슬롯을 `failed`로 적는다.
- 파이프라인은 확률·임계값을 다시 계산하지 않는다.

## 4. E에게 확인할 것

1. 위 ①~③ 모양으로 작성 가능한지
2. 부분 이력 행(최근 6칸 중 빈칸 있음)을 추론 대상에 넣을지 — 지금 PR #61의 `inference_eligible`은 6칸이 모두 있어야 True라 버전 3(partial-history) 모델이 처리할 수 있는 행도 빠진다(research R10)
