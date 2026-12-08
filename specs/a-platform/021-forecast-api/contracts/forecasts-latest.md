# 계약: `GET /api/forecasts/latest`

- **제공**: 대시보드 API (`services/dashboard-api/app/forecasts.py`, A)
- **사용**: 관제 화면 v3 (`smokestack-guard-web-v3/src/forecast/api.ts`)
- **원천**: 019 `ml.*` (RDS 복사본). 칸별 출처는 [data-model.md](../data-model.md)

## 요청

```http
GET /api/forecasts/latest
Authorization: Bearer <Cognito 액세스 토큰>
Accept-Encoding: gzip
```

- 매개변수 없음. 로그인한 **회원**만. 아니면 다른 대시보드 경로와 같은 401·403.
- 응답은 `Content-Encoding: gzip`(서버 공통 압축, 1KB 이상).

## 응답 200

```json
{
  "as_of": "2026-12-08T16:30:00",
  "generated_at": "2026-12-08T16:52:41",
  "rules_version": "v2",
  "forecasts": [
    {
      "site_id": "PV-17",
      "stack_no": "1",
      "stack_key": "울산광역시|온산그린에너지(주)|1",
      "facility_name": "온산그린에너지(주)",
      "region": "울산 울주군",
      "item": "nox",
      "measured_at": "2026-12-08T16:30:00",
      "ratio_pct": 72.4,
      "stage": "경고",
      "rule": "model_entry",
      "entry_prob_60m": 0.62,
      "threshold": 0.481,
      "pred_ratio_60m": 84.1,
      "model_id": "N5.2-C",
      "history_cohort": "complete",
      "shap_top3": [
        { "feature": "ratio_slope_3h", "value": 3.1, "value_unit": "%p", "contribution": 0.84 },
        { "feature": "headroom_pct", "value": 17.6, "value_unit": "%p", "contribution": 0.41 },
        { "feature": "ratio_rolling_max_3h", "value": 81.0, "value_unit": "%", "contribution": -0.12 }
      ],
      "last_outcome": { "predicted_entry": false, "actual_max_ratio": 74.9, "result": "맞춤" }
    }
  ]
}
```

### 묶음 칸

| 칸 | 형 | 뜻 |
|---|---|---|
| `as_of` | string \| null | 판정 기준 시각(KST, 물질별 최신 중 늦은 쪽). 판정 없으면 null |
| `generated_at` | string \| null | 그 회차 추론이 끝난 시각(KST) |
| `rules_version` | string \| null | 판정 규칙 버전(`v2`) |
| `forecasts` | array | 굴뚝·물질별 예측. 판정 없으면 `[]` |

### `forecasts[]` 칸 (v3 `StackForecast`, `history_ratio` 제외)

| 칸 | 형 | 뜻 |
|---|---|---|
| `site_id` | string | 사업장 id. `/api/sites`의 `id`와 같다 |
| `stack_no` | string | 굴뚝 번호. `/api/sites` `stacks[].code`·`/api/day` 화면 키 `"{site_id}:{stack_no}"`와 같다 |
| `stack_key` | string | 원본 굴뚝 키 |
| `facility_name` | string | 사업장 이름 |
| `region` | string | 짧은 시도 + 시군구 |
| `item` | `"nox"` \| `"sox"` | 물질 |
| `measured_at` | string | 이 판정의 기준 시각(KST). 물질마다 다를 수 있다 |
| `ratio_pct` | number \| null | 지금 비율(기준 대비 %) |
| `stage` | string | `정상`·`주의`·`경고`·`위험`·`초과`·`판단 보류` |
| `rule` | string | 판정 규칙 이름. `model_entry` = AI 사전 예측 |
| `entry_prob_60m` | number \| null | 60분 안 위험선(90%) 진입 확률 0~1 |
| `threshold` | number \| null | 그 분류 모델의 임계값 |
| `pred_ratio_60m` | number \| null | 60분 뒤 예상 비율(%). **NOx·SOx 같은 뜻, 참고값(판정에 쓰지 않음)**. 변화량은 화면이 `pred − ratio`로 |
| `model_id` | string \| null | 분류 모델 이름(예: `N5.2-C`) |
| `history_cohort` | `"complete"` \| `"partial"` \| null | 분류 모델 이력 구분(SOx 짧은 이력은 `partial`) |
| `shap_top3` | array | 분류 모델 근거 1~3위. `contribution`은 **log-odds, 방향(+ 올림, − 내림)만 의미**. 없으면 `[]` |
| `last_outcome` | object \| null | 60분 전 예측의 결과. `result`: `맞춤`·`놓침`·`헛경보`·`채점 불가` |

## 약속

1. 값이 없으면 `null`(0·빈 문자열로 채우지 않는다). 근거가 없으면 `[]`.
2. `stage`·`rule`은 저장된 판정 그대로. API는 판정을 다시 계산하지 않는다.
3. 같은 `(site_id, stack_no, item)`은 한 번만.
4. 순서: 단계 위험도 → 지금 비율 내림차순 → 사업장·굴뚝·물질.
5. 화면은 **모르는 칸을 무시**한다. 서버는 칸을 더할 수 있고, 기존 칸의 이름·뜻을 바꾸려면 이 문서를 먼저 고친다.
6. 지연 판단은 화면이 한다: `지금 − generated_at > 70분`(두 번 연속 계산이 빠짐) → "AI 예측 지연". `generated_at`이 `null`이면 `지금 − as_of > 150분`. `as_of`로 90분을 재면 안 된다 — 공개 API 반영이 늦어 정상 운영에서도 `as_of`는 82~112분 전이다(2026-12-08 측정).
7. 숫자 반올림: 비율(`ratio_pct`·`pred_ratio_60m`·`actual_max_ratio`)과 근거 `value`는 소수 2자리, 확률·임계값(`entry_prob_60m`·`threshold`)과 근거 `contribution`은 소수 4자리. 원천은 그대로 두고 응답만 줄인다(4,000행 압축 538KB → 218KB, 2026-12-08 측정). 화면 표시(비율 1자리, 확률 %)에는 영향이 없다.

## 오류

| 상황 | 응답 |
|---|---|
| 로그인 없음·회원 아님 | 401·403 (기존 대시보드와 같음) |
| DB 연결 불가 | 503 (서버 공통 처리) |
| 판정 없음 | **200** + `forecasts: []` |
