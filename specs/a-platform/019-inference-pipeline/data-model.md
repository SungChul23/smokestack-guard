# Data Model: 추론 파이프라인 틀

## 1. 모델 슬롯 (Terraform 변수)

| 슬롯 | 항목 | 종류 | 값 |
|---|---|---|---|
| `nox_clf` | nox | 분류 | `model.tar.gz` S3 경로 또는 빈 문자열 |
| `sox_clf` | sox | 분류 | 같음 |
| `nox_reg` | nox | 회귀 | 같음 |
| `sox_reg` | sox | 회귀 | 같음 |

- 활성 슬롯 = `inference_code_uri != ""` 이고 슬롯 값 `!= ""`.
- 엔드포인트 이름: `tms-inference-<슬롯, _를 -로>` (예: `tms-inference-nox-clf`). 모델 ID는 이름에 넣지 않는다.
- 호출 Lambda는 환경 변수 `SLOTS` = `{"nox_clf": {"item": "nox", "endpoint": "..."}, …}` (활성 슬롯만)로 받는다.

## 2. 결과 버킷 `smokestack-tms-inference-952900391026`

```
gold/features/dt=YYYY-MM-DD/<run_id>.json.gz          판정 대상 전체 (90일 뒤 삭제)
gold/predictions/dt=YYYY-MM-DD/<run_id>/<slot>.json   엔드포인트 응답 원문 (보관)
gold/decisions/dt=YYYY-MM-DD/<run_id>.json.gz         최종 판정 (보관)
state/latest.json                                     마지막 성공 실행
code/<버전>/sourcedir.tar.gz                          추론 코드 (E, 덮어쓰지 않음)
```

- `run_id` = `<as_of KST, YYYYMMDDTHHMM>-<실행 이름 앞 8자>` — 같은 기준 시각의 재실행도 파일이 따로 남는다.
- `dt`는 기준 시각(KST)의 날짜.
- 값이 없으면 `null`(NaN을 쓰지 않음). gzip JSON인 이유: 호출·판정 Lambda가 pandas 없이 읽고, 엔드포인트 요청도 JSON이다(약 1,000행, 수백 KB).

### `state/latest.json`

| 칸 | 뜻 |
|---|---|
| `source_changed_at` | 처리한 수집기 상태의 `last_changed_at` |
| `as_of` | 기준 시각(KST) |
| `run_id` | 실행 id |

### 판정 대상 행 (`gold/features/…`)

창(최근 4시간) 안에 Silver 행이 있는 nox·sox 굴뚝·항목 전부를 기준 시각(`as_of` = 창 안 가장 최근 측정 시각)에 대해 남긴다. `not_monitored`(기준치 없음 = 그 항목을 재지 않는 굴뚝)는 판정 대상이 아니므로 뺀다.

| 칸 | 출처 | 뜻 |
|---|---|---|
| `stack_key` | Silver `지역|사업장|굴뚝번호` | 피처의 `stack_code`와 같은 값 |
| `item` | Silver | nox · sox |
| `measured_at` | Silver `ts_kst` | = `as_of` |
| `status` | Silver | ok · stopped · checking · no_signal · maintenance · inspection · ambiguous · other, 창 안에 행이 있었지만 기준 시각에 없으면 `missing`(늦음·끊김) |
| `ratio_pct` | Silver `ratio × 100` | 현재 비율 (상태 이상이면 null) |
| `inference_eligible` | PR #61 | 피처가 없으면 false |
| `features` | PR #61 | 22개 칸 이름 → 값 (피처가 없으면 null) |
| `history` | Silver | SOx 부분 이력 행만: 최근 6칸 증빙(현재, -30 … -150분), ok가 아닌 칸·없는 칸은 null (contracts §2, research R14) |

### 판정 행 (`gold/decisions/…`)

| 칸 | 뜻 |
|---|---|
| `stack_key`, `item`, `measured_at` | 키 |
| `stage` | 정상 · 주의 · 경고 · 위험 · 초과 · 판단 보류 |
| `rule` | 맞은 규칙 이름 (예: `current_exceed`, `observation_invalid`) |
| `rules_version` | 규칙 파일 버전 |
| `ratio_pct` | 현재 비율 |
| `entry_prob_60m` | 분류 슬롯 확률 (없으면 null) |
| `entry_pred_60m` | 모델별 임계값으로 판정한 분류 결과 (정수 0·1, 없으면 null). 다른 형(`true`·`1.0`)은 null로 보아 AI 경고가 켜지지 않는다. Gold 판정 행에만 있고 RDS `ml.decision`에는 열이 없다(아래 §ml.decision) |
| `pred_ratio_60m` | 대표 회귀 슬롯의 60분 후 기준대비율 (없으면 null) |
| `model_ids` | 쓴 슬롯 → 모델 ID (없으면 `{}`) |

## 3. 판정 규칙 v2

[규칙 파일](../../../services/tms-inference/rules.json)의 위에서부터 처음 맞는 규칙을 적용한다.

| 우선순위 | 조건 | 단계 |
|---|---|---|
| 1 | 현재 관측 상태가 정상(ok)이 아니거나 기준대비율이 결측·비유한 | 판단 보류 |
| 2 | 현재 100% 이상 | 초과 |
| 3 | 현재 90% 이상 | 위험 |
| 4 | 분류 응답의 `entry_pred_60m = 1` | 경고 |
| 5 | 현재 80% 이상 | 경고 |
| 6 | 현재 70% 이상 | 주의 |
| 7 | 그 외 유효 관측 | 정상 |

실측이 유효하면 추론 부적격이거나 슬롯이 실패해도 현재 비율로 판정한다.
판정 단위는 `(stack_key, item, measured_at)`이다. 분류 확률 및 판정값이 누락되면 각각 `null`로 기록한다.

| 물질 | 분류 모델 | 대표 회귀 슬롯 | 회귀 모델 |
|---|---|---|---|
| NOx | N5.2-C | `nox_delta_reg` | N6.2-R |
| SOx | S5.1-C | `sox_reg` | S6.3-R |

분류 결과는 엔드포인트가 모델별 저장 임계값을 적용해 산출한다. 대표 회귀 슬롯의
`pred_ratio_60m`은 60분 후 기준대비율(%)이며 참고 정보로 제공한다. N6.2-R은
엔드포인트에서 현재값을 더해 복원한 결과를 제공한다. 대표 회귀 슬롯이 실패하면 예측값은 `null`이다.
`primary_reg`에는 물질과 일치하는 회귀 슬롯을 지정한다. 설정이 생략된 물질은 직접 회귀 슬롯을 사용한다.
그 밖의 활성 회귀 슬롯은 예측 기록과 채점에 사용한다.

## 4. RDS (`009_ml.sql`)

### `ml.run` — 실행마다 1행

| 칸 | 형 | 뜻 |
|---|---|---|
| `run_id` | text PK | |
| `as_of` | timestamp | 기준 시각(KST 벽시계) |
| `source_changed_at` | timestamptz | |
| `started_at`, `finished_at` | timestamptz | |
| `n_targets` | integer | 판정 대상 행 |
| `n_eligible` | integer | 추론 조건 만족 |
| `stage_counts` | jsonb | `{단계: 수}` |
| `slots` | jsonb | `{slot: {model_id, status, rows, ms}}` (status: ok · skipped · failed). SOx 분류는 부분 이력 결과 `partial_status`·`partial_rows`도 둔다. 판정·저장은 `status = ok`이거나 부분 이력 슬롯의 `partial_status = ok`인 슬롯의 예측 파일을 같은 규칙(`common.prediction_uri`)으로 읽는다 |
| `code_uri` | text | 추론 코드 위치(없으면 null) |
| `rules_version` | text | |
| `result` | text | `ok` · `skipped_no_model` · `partial` |
| `decisions_uri` | text | |

### `ml.decision` — (기준 시각, 굴뚝, 항목)마다 1행. 다시 실행하면 덮어씀

PK `(measured_at, stack_key, item)`. 칸은 §2 판정 행 + `run_id`, `written_at`. `stage`는 6개 값 중 하나(CHECK). 단, `entry_pred_60m`은 열로 두지 않는다(#124 결정): 같은 값이 `ml.prediction."values"`(분류 슬롯)에 있고 현황판 채점 뷰도 거기서 읽는다. AI 사전 경고 여부는 `rule = 'model_entry'`로 구분한다.

### `ml.prediction` — (기준 시각, 굴뚝, 항목, 슬롯)마다 1행

PK `(measured_at, stack_key, item, slot)`. 칸 `run_id`, `model_id`, `"values"` jsonb(확률·예측값·`entry_pred_60m`·`threshold` 등 응답 칸), `written_at`. 마이그레이션 010(2026-12-01): `history_cohort`(complete·partial), `shap_status`, `contribution_unit`(분류 log_odds · 회귀 ratio_pct), `base_value`, `raw_margin`.

### `ml.explanation` — 예측 1행에 설명 여러 행

PK `(measured_at, stack_key, item, slot, rank)`, 칸 `feature`, `contribution`, `value`, `value_unit`(010). 응답의 `shap.top3`(순위 1~3).

### `ml.alert_sent` — 알림 멱등

PK `(stack_key, item, measured_at)`, 칸 `prev_stage`, `stage`, `rule`, `run_id`, `sent_at`.

### `ml.v_decision_outcome` — 예측-실제 연결 (뷰)

`ml.decision` 각 행 + `obs.measurement_30m`의 +30·+60분 관측:

| 칸 | 뜻 |
|---|---|
| `actual_max_ratio_60m` | +30·+60분 비율 중 큰 값 |
| `actual_entry_60m` | 위 값 ≥ 90 (두 칸 다 없으면 null) |
| `actual_ratio_60m` | +60분 비율 (학습 라벨 `label_ratio_60m`과 같은 정의) |

관측이 아직 없으면 null.

### 계정

| 계정 | 권한 |
|---|---|
| `tms_inference` (새, IAM 인증) | `ml` 읽기·쓰기, `ref`·`obs` 읽기 |
| `tms_app` (D) | `ml` 읽기(뷰 포함) |

## 5. 단계 변경 판정 (저장 단계, `save.ALERT_SQL`)

- 굴뚝·항목마다 이번 판정 단계와 **직전의 "판단 보류가 아닌" 판정**(`ml.decision`에서 `measured_at < 이번`이고 `stage <> '판단 보류'`인 가장 최근 행)을 비교한다.
- 순서 `정상(0) < 주의(1) < 경고(2) < 위험(3) < 초과(4)`. 이번이 더 높고 `ml.alert_sent`에 새로 들어간 행만 알림.
- "판단 보류"는 비교하지 않는다. 이번이 보류면 알림 없음. 보류를 건너뛰고 비교하므로 "정상 → 보류 → 위험"은 정상 → 위험으로 알린다(데이터가 돌아온 뒤 오른 경우를 놓치지 않게).
- 판단 보류가 아닌 직전 판정이 없으면(처음 본 굴뚝) 알림 없음. 첫 실행에 알림이 몰리지 않게 한다.
- 알림 본문은 저장 단계가 만든다: 높은 단계부터 한 줄씩(`[위험] 지역|사업장|배출구 NOX: 주의 → 위험 (규칙, 현재 %)`), 최대 50줄, 나머지는 개수만. 전체 수는 `n_changed`.

## 6. 상태 머신 입력·출력

입력: `{"force": false}` (선택 `force`: 확인 단계를 무시하고 진행)

| 단계 | 출력 (요약만, 256KB 제한) |
|---|---|
| precheck | `{has_new, source_changed_at}` |
| features | `{run_id, as_of, features_uri, n_targets, n_eligible}` |
| invoke | `{slots: {slot: {status, rows, uri, model_id}}, result}` |
| decide | `{decisions_uri, rules_version, stage_counts}` |
| save | `{saved, n_changed, changed: [{stack_key, item, prev_stage, stage, rule}] (최대 50), message?}` |
