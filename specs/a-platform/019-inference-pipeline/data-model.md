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

## 2. S3 파일 (`sagemaker-ap-northeast-2-952900391026`)

```
serving/
├── code/<버전>/sourcedir.tar.gz        # 추론 코드 (E 작성, 사람이 올림, 덮어쓰지 않음)
├── state/latest.json                    # 마지막으로 성공한 실행
└── runs/<run_id>/
    ├── features.parquet                 # 피처 행 전체(조건 미달 포함)
    ├── features.json                    # 요약
    ├── predictions/<slot>.json          # 엔드포인트 응답 원문 (슬롯별)
    └── invoke.json                      # 슬롯별 결과 상태
```

- `run_id` = `<as_of KST, YYYYMMDDTHHMM>-<실행 이름 앞 8자>` — 같은 기준 시각의 재실행도 파일이 따로 남는다.
- `serving/runs/` 30일 수명 주기(이 버킷의 다른 경로에는 규칙을 두지 않는다).

### `state/latest.json`

| 칸 | 뜻 |
|---|---|
| `source_changed_at` | 처리한 수집기 상태의 `last_changed_at` |
| `as_of` | 기준 시각(KST, 피처의 가장 최근 슬롯) |
| `run_id` | 실행 id |
| `written_at` | 쓴 시각(UTC) |

### 피처 행 (`features.parquet`)

PR #61 `INFERENCE_COLUMNS` 그대로(칼럼 이름 `stack_code`는 `stack_key`와 같은 값). 엔드포인트로 보내는 피처는 이 중 22개(`contracts/inference-endpoint.md`).

## 3. RDS 표 (`009_ml.sql`)

### `ml.run` — 실행마다 1행

| 칸 | 형 | 뜻 |
|---|---|---|
| `run_id` | text PK | |
| `as_of` | timestamp | 기준 시각(KST 벽시계) |
| `source_changed_at` | timestamptz | |
| `started_at`, `finished_at` | timestamptz | |
| `n_stacks` | integer | 피처 행 수(굴뚝·항목) |
| `n_eligible`, `n_excluded` | integer | 추론 조건 만족·미달 |
| `slots` | jsonb | `{slot: {model_id, status, rows, ms}}` (status: ok · skipped · failed) |
| `code_uri` | text | 추론 코드 위치(없으면 null) |
| `result` | text | `ok` · `skipped_no_model` · `partial` · `failed` |
| `features_uri` | text | |

### `ml.prediction` — (기준 시각, 굴뚝, 항목, 슬롯)마다 1행

| 칸 | 형 | 뜻 |
|---|---|---|
| `measured_at` | timestamp | 기준 시각 |
| `stack_key` | text | `지역|사업장|배출구` (사업장은 `ref.v_stack`으로 연결) |
| `item` | text | nox · sox |
| `slot` | text | nox_clf … |
| `run_id` | text | 마지막으로 쓴 실행 |
| `model_id` | text | 응답 또는 모델 메타데이터의 ID |
| `stage` | text null | 정상·주의·경고·위험·초과 (E 규칙, 없으면 null) |
| `values` | jsonb | 응답의 나머지 칸 그대로 (형식은 E) |
| `written_at` | timestamptz | |

PK `(measured_at, stack_key, item, slot)`. 다시 실행하면 덮어쓴다.

### `ml.explanation` — 예측 1행에 설명 여러 행 (틀 단계에서는 비어 있음)

PK `(measured_at, stack_key, item, slot, rank)`, 칸 `feature text`, `contribution double precision`, `value double precision`.

### `ml.alert_sent` — 알림 멱등

PK `(stack_key, item, measured_at)`, 칸 `prev_stage`, `stage`, `run_id`, `sent_at`.

### 계정

| 계정 | 권한 |
|---|---|
| `tms_inference` (새, IAM 인증) | `ml` 읽기·쓰기, `ref` 읽기 |
| `tms_app` (D) | `ml` 읽기 |

## 4. 단계 변경 판정

- 굴뚝·항목마다 이번 기준 시각의 단계(분류 슬롯 응답의 `stage` 우선, 없으면 회귀 슬롯)와 **직전 기준 시각**의 단계를 비교한다.
- 순서 `정상(0) < 주의(1) < 경고(2) < 위험(3) < 초과(4)`. 이번이 더 높고 `ml.alert_sent`에 새로 들어간 행만 알림.
- 단계 값이 없으면 판정하지 않는다(틀 단계의 기본 상태).

## 5. 상태 머신 입력·출력

입력(예약·수동): `{"force": false}` (선택 `force`: 확인 단계를 무시하고 진행)

단계 사이 값(요약만, 256KB 제한):

| 단계 | 출력 |
|---|---|
| precheck | `{has_new, source_changed_at}` |
| features | `{run_id, as_of, features_uri, n_stacks, n_eligible, n_excluded}` |
| invoke | `{run_id, slots: {slot: {status, rows, uri, model_id}}, result}` |
| save | `{changed: [{stack_key, item, prev_stage, stage}], saved_rows}` |
