# Data Model: AI 예측 화면 실데이터 연결 (021)

새 표·뷰는 없다. 019 `ml.*`와 `ref.*`를 읽어 응답을 조립한다. 원천 계약: [019 data-model](../019-inference-pipeline/data-model.md), [019 inference-endpoint](../019-inference-pipeline/contracts/inference-endpoint.md).

## 원천 → 응답 칸

| 응답 칸 (`StackForecast`) | 원천 | 규칙 |
|---|---|---|
| `site_id` | `ref.site.site_id` (`ref.v_stack.site_id`) | 사업장 정보가 없으면 행을 뺀다 |
| `stack_no` | 화면 키 `"{site_id}:{code}"`의 `code` (`stack_keys`) | 같은 사업장·번호 겹침은 `-2` 붙은 그대로 |
| `stack_key` | `ml.decision.stack_key` | 원본 키 그대로(지역\|사업장\|배출구) |
| `facility_name` | `ref.site.display_name` | |
| `region` | `ref.site.region_sido`·`region_sigungu`·`address` | `SHORT[시도] + " " + sigungu_of(주소, 시군구)` |
| `item` | `ml.decision.item` | `nox` · `sox` |
| `measured_at` | `ml.decision.measured_at` | KST ISO `YYYY-MM-DDTHH:MM:SS` |
| `ratio_pct` | `ml.decision.ratio_pct` | null 그대로 |
| `stage` | `ml.decision.stage` | 그대로 (`정상`·`주의`·`경고`·`위험`·`초과`·`판단 보류`) |
| `rule` | `ml.decision.rule` | 그대로 (v2: `observation_invalid`·`current_exceed`·`current_danger`·`model_entry`·`current_warn`·`current_caution`·`normal`) |
| `entry_prob_60m` | `ml.decision.entry_prob_60m` | null 그대로 |
| `pred_ratio_60m` | `ml.decision.pred_ratio_60m` | 절대 비율 %, null 그대로 (research R4) |
| `threshold` | `ml.prediction."values"->>'threshold'` (그 시각·그 물질 분류 슬롯) | 분류 예측 행이 없으면 null |
| `model_id` | `ml.prediction.model_id` (분류 슬롯) | 없으면 null |
| `history_cohort` | `ml.prediction.history_cohort` (분류 슬롯) | `complete`·`partial`·null |
| `shap_top3` | `ml.explanation` (분류 슬롯, `rank` 1~3 오름차순) | `{feature, value, value_unit, contribution}`. `value_unit` null → `""`, `value` null인 근거는 뺀다. 없으면 `[]` |
| `last_outcome` | 60분 전 `ml.v_decision_outcome` + 그 시각 분류 예측 | 아래 "직전 채점" |

`history_ratio`는 응답에 없다(research R7). 화면이 `/api/day`에서 채운다.

분류 슬롯 이름: `{item}_clf` (`nox_clf`, `sox_clf`). 회귀 슬롯은 읽지 않는다.

## 직전 채점 (`last_outcome`)

대상: 같은 `stack_key`·`item`, `measured_at = 이 행의 measured_at − 60분`.

| 60분 전 분류 예측 `entry_pred_60m` | 뷰 `actual_entry_60m` | `result` |
|---|---|---|
| 1 | true | `맞춤` |
| 0 | false | `맞춤` |
| 0 | true | `놓침` |
| 1 | false | `헛경보` |
| 0 또는 1 | null | `채점 불가` |
| 그 시각 분류 예측 행 없음 | — | `last_outcome = null` |

- `predicted_entry` = (`entry_pred_60m` = 1). 정수 1만 참(019 계약: 다른 형은 없는 것으로 본다).
- `actual_max_ratio` = 뷰 `actual_max_ratio_60m`(null 그대로).
- 판정 행이 60분 전에 없으면(새 굴뚝 등) `last_outcome = null`.

## 응답 묶음

| 칸 | 원천 | 규칙 |
|---|---|---|
| `as_of` | 물질별 최신 `ml.decision.measured_at` 중 늦은 쪽 | 판정 없으면 null |
| `generated_at` | 그 회차 판정 행들의 `run_id` → `ml.run.finished_at` 최댓값 | KST ISO |
| `rules_version` | 판정 행의 `rules_version` 고유값 (`", "`로 이음) | 보통 `v2` |
| `forecasts` | 위 `StackForecast` 목록 | 판정 없으면 `[]` |

## 정렬

1. 단계: `초과` → `위험` → `경고` → `주의` → `정상` → `판단 보류`
2. `ratio_pct` 내림차순(null은 뒤)
3. `site_id`, `stack_no`, `item`

## 검증 규칙 (시험)

- 같은 `(site_id, stack_no, item)`이 두 번 나오지 않는다.
- `stage`가 `판단 보류`면 응답은 원천 그대로(확률·예상이 있어도 지우지 않는다. 화면이 판단).
- 숫자 칸은 숫자 또는 null. NaN은 없다(019가 null로 저장).
