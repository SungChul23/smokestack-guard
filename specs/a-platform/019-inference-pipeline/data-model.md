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
| `rule` | 맞은 규칙 이름 (예: `current_exceed`, `insufficient_history`) |
| `rules_version` | 규칙 파일 버전 |
| `ratio_pct` | 현재 비율 |
| `entry_prob_60m` | 분류 슬롯 확률 (없으면 null) |
| `pred_ratio_60m` | 회귀 슬롯 예측값 (없으면 null) |
| `model_ids` | 쓴 슬롯 → 모델 ID (없으면 `{}`) |

## 3. 규칙 파일 (`services/tms-inference/rules.json`)

```json
{
  "version": "v1",
  "rules": [
    {"name": "status_not_ok",        "when": {"status_not_ok": true},  "stage": "판단 보류"},
    {"name": "insufficient_history", "when": {"eligible": false, "has_model": false}, "stage": "판단 보류"},
    {"name": "current_exceed",       "when": {"ratio_gte": 100},       "stage": "초과"},
    {"name": "current_danger",       "when": {"ratio_gte": 90},        "stage": "위험"},
    {"name": "current_warn",         "when": {"ratio_gte": 80},        "stage": "경고"},
    {"name": "current_caution",      "when": {"ratio_gte": 70},        "stage": "주의"},
    {"name": "normal",               "when": {},                       "stage": "정상"}
  ]
}
```

- v1(2026-12-01): `insufficient_history`에 `has_model: false`를 더해, 모델 결과가 온 SOx 부분 이력 행은 판단 보류로 끝내지 않는다.
- `primary_reg`(2026-12-07, #106 E 리뷰): 물질별 **주 회귀 슬롯**. 판정 행 `pred_ratio_60m`과 `pred_*` 조건은 이 슬롯 값만 쓴다. 없으면 직접 회귀 `{item}_reg`. 직접(`*_reg`)·변화량(`*_delta_reg`) 중 E가 선정한 슬롯으로 바꾸며, 같은 물질의 회귀 슬롯이 아니면 판정 실패. 나머지 회귀 슬롯은 `ml.prediction` 기록과 채점에만 쓴다. 운영은 물질별 분류 1개 + 회귀 1개다.
- 위에서부터 보고 처음 맞는 규칙으로 정한다. `when`의 조건은 모두 만족해야 맞는다. 빈 `when`은 항상 맞는다(마지막 줄).
- 조건 칸(이 밖의 칸이면 판정 실패):

| 칸 | 값 | 뜻 |
|---|---|---|
| `status_not_ok` | bool | `status != ok` |
| `eligible` | bool | `inference_eligible` |
| `has_model` | bool | 이 항목의 분류 또는 회귀 결과가 있음 |
| `ratio_gte` · `ratio_lt` | 수 | 현재 비율 |
| `prob_gte` · `prob_lt` | 수 | 분류 확률 (결과 없으면 이 조건은 안 맞음) |
| `pred_gte` · `pred_lt` | 수 | 회귀 예측값 (결과 없으면 안 맞음) |

- 모델 규칙 예(E가 정하면 `current_danger` 위 등에 더함): `{"name": "model_entry", "when": {"prob_gte": 0.318}, "stage": "위험"}`, `{"name": "model_ratio_warn", "when": {"pred_gte": 80, "pred_lt": 90}, "stage": "경고"}`.
- 분류 모델은 현재 비율 < 90인 행으로만 학습했다(`label_entry_60m`는 이미 90 이상이면 비어 있음). 그래서 90 이상은 현재 값 규칙이 먼저 판정하는 것이 학습과 맞다.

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
| `slots` | jsonb | `{slot: {model_id, status, rows, ms}}` (status: ok · skipped · failed) |
| `code_uri` | text | 추론 코드 위치(없으면 null) |
| `rules_version` | text | |
| `result` | text | `ok` · `skipped_no_model` · `partial` |
| `decisions_uri` | text | |

### `ml.decision` — (기준 시각, 굴뚝, 항목)마다 1행. 다시 실행하면 덮어씀

PK `(measured_at, stack_key, item)`. 칸은 §2 판정 행 + `run_id`, `written_at`. `stage`는 6개 값 중 하나(CHECK).

### `ml.prediction` — (기준 시각, 굴뚝, 항목, 슬롯)마다 1행

PK `(measured_at, stack_key, item, slot)`. 칸 `run_id`, `model_id`, `"values"` jsonb(확률·예측값·`entry_pred_60m`·`threshold` 등 응답 칸, 판정 칸은 참고로만), `written_at`. 마이그레이션 010(2026-12-01): `history_cohort`(complete·partial), `shap_status`, `contribution_unit`(분류 log_odds · 회귀 ratio_pct), `base_value`, `raw_margin`.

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
