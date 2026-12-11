# Data Model: 팀 운영 현황판 (020)

현황판이 읽는 것은 **DB 뷰**(모델·플랫폼, research R5)와 **매일 요약 기록**(수집·계약·에이전트·비용, research R12)이다. 계산 규칙은 뷰 한 곳에만 둔다. Quick은 뷰를 가져와(SPICE) 합치고 그린다.

- 원본(바꾸지 않음): 019 `ml.decision`, `ml.prediction`, `ml.run`, `ml.v_decision_outcome` / 012 `obs.measurement_30m`
- 새로 만듦: 마이그레이션 `services/dashboard-load/migrations/011_ops_views.sql` — 계정 1개 + 뷰 5개
- 시각은 모두 KST 벽시계 `timestamp`(시간대 없음). `obs`·`ml`과 같다.

```
ml.decision ─┬─ ml.v_decision_outcome (019: +30·+60분 실제, 정답)
ml.prediction┤
ml.run ──────┘
      │
      ▼  011_ops_views.sql
ml.v_ops_model_score  (회차×항목×슬롯×모델: 맞춤·놓침·헛경보·채점 불가, 회귀 오차)
ml.v_ops_coverage     (회차×항목×이유: 실제 진입 중 모델이 본 것·못 본 것)
ml.v_ops_cases        (사례 행: 잡음·놓침·헛경보·못 봄)
ml.v_ops_stage        (회차×항목×단계: 판정 분포)
ml.v_ops_run          (실행마다: 소요 시간·대상·판단 보류·호출 시간)
      │  SELECT만 (tms_ops_reader)
      ▼
Quick 데이터셋 5개 (SPICE, 증분 30분) → 현황판 탭 "모델" · "플랫폼"

S3 실행 기록·서버 로그·비용 탐색기 → tms-ops-collect(매일) → 현황판 버킷 JSONL → Athena tms_ops.* → Quick 데이터셋 4개 (SPICE, 매일) → 탭 "수집" · "데이터 계약" · "에이전트" · 플랫폼 탭 비용
```

## 1. 공통 정의

| 용어 | 정의 | 출처 |
|---|---|---|
| 회차 | 판정 기준 시각 `measured_at`(30분 칸). 같은 칸을 다시 돌리면 판정이 덮어써지므로 회차당 판정은 하나 | `ml.decision` PK |
| 진입 예측 | 분류 모델 응답 `entry_pred_60m = 1`(모델이 자기 임계값으로 정함) | `ml.prediction."values"` |
| 실제 진입 | `actual_entry_60m = true`: +30·+60분 중 하나라도 비율 ≥ 90. 둘 다 있고 둘 다 90 미만이면 false. 정해지지 않으면 null | 019 `ml.v_decision_outcome` (학습 라벨과 같음) |
| 채점 불가 | `actual_entry_60m IS NULL` (60분 뒤 값이 아직 없거나 관측이 비어 있음) | 같음 |
| 모델이 봄 | 판정에 분류 확률이 있음(`ml.decision.entry_prob_60m IS NOT NULL`) | 019 |
| 진입 위험 대상 | 기준 시각 비율이 90 미만이거나 비율이 없는(상태 이상) 행. 이미 90 이상인 행은 분류 모델 대상이 아니므로 커버리지에서 뺀다 | 019 invoke 규칙 |

## 2. `ml.v_ops_model_score` — 모델 채점 (모델 탭 KPI·추이)

**단위**: `measured_at × item × slot × model_id` 한 행.

| 칸 | 형 | 정의 |
|---|---|---|
| `measured_at` | timestamp | 회차 |
| `measured_date` | date | `measured_at::date` (일 단위 그래프·증분 갱신 기준) |
| `item` | text | `nox` · `sox` |
| `slot` | text | `nox_clf` · `sox_clf` · `nox_reg` · `sox_reg` |
| `model_id` | text | 예: `N4.1-C`, `S3-C` |
| `threshold` | double | 응답의 `threshold`(분류만, 참고 표시용) |
| `n_pred` | int | 예측 행 수 |
| `tp` | int | 분류: 진입 예측 ∧ 실제 진입 |
| `tn` | int | 분류: ¬진입 예측 ∧ 실제 진입 = false |
| `fp` | int | 분류: 진입 예측 ∧ 실제 진입 = false |
| `fn` | int | 분류: ¬진입 예측 ∧ 실제 진입 = true |
| `unscored` | int | 실제 진입 null |
| `reg_n` | int | 회귀: 예측 비율과 60분 뒤 실제 비율이 모두 있는 행 |
| `reg_abs_err_sum` | double | 회귀: Σ\|예측 비율 − 60분 뒤 실제 비율\| (MAE = 합 ÷ `reg_n`) |

- 분류 슬롯은 `reg_*`이 0, 회귀 슬롯은 `tp…fn`이 0이다.
- 회귀는 슬롯이 채워지면 자동으로 행이 생긴다(FR-015). 지금은 분류 두 슬롯만 있다.
- 검증 기준(12-01): 15:30 `nox_clf`·`N4.1-C` → tp 5 · tn 1,579 · fn 6 · fp 21 · unscored 69 / 12:30 `sox_clf`·`S3-C` → tp 0 · fp 3.

**Quick 계산 필드**(기간 합계로 계산한다. 회차별 비율을 평균내지 않는다):

| 이름 | 식 | 0일 때 |
|---|---|---|
| 재현율 | `sum(tp) / (sum(tp)+sum(fn))` | 분모 0 → 비움, 화면 문구 "계산 불가(실제 진입 없음)" |
| 정밀도 | `sum(tp) / (sum(tp)+sum(fp))` | 분모 0 → 비움, "계산 불가(진입 예측 없음)" |
| 회차당 헛경보 | `sum(fp) / distinct_count(measured_at)` | — |
| 채점 비율 | `1 - sum(unscored)/sum(n_pred)` | — |
| MAE(회귀) | `sum(reg_abs_err_sum) / sum(reg_n)` | 분모 0 → 비움 |

## 3. `ml.v_ops_coverage` — 모델 커버리지

**단위**: `measured_at × item × reason` 한 행. 대상은 **진입 위험 대상 중 실제 진입한 행**만이다.

| 칸 | 형 | 정의 |
|---|---|---|
| `measured_at`, `measured_date`, `item` | | 위와 같음 |
| `reason` | text | `모델이 봄` (확률 있음) · `상태 이상` (`rule = status_not_ok`) · `이력 부족` (`rule = insufficient_history`) · `모델 없음` (그 밖: 그 항목 슬롯이 비어 있던 회차 등) |
| `n_entered` | int | 실제 진입 건수 |
| `n_caught` | int | `reason = 모델이 봄` 중 진입 예측(`entry_pred_60m = 1`)이었던 건수 |

- 검증 기준: 15:30 NOx → 모델이 봄 11(잡음 5), 상태 이상 10, 이력 부족 2.
- 커버리지 = `sum(n_entered where reason='모델이 봄') / sum(n_entered)`.

## 4. `ml.v_ops_cases` — 사례 목록

**단위**: 판정 한 행(`measured_at × stack_key × item`). 아래 중 하나인 행만 남긴다(전체 판정의 1% 안팎).

| `case_type` | 조건 |
|---|---|
| `잡음` | 진입 예측 ∧ 실제 진입 |
| `놓침` | 모델이 봄 ∧ ¬진입 예측 ∧ 실제 진입 |
| `헛경보` | 진입 예측 ∧ 실제 진입 = false |
| `못 봄` | 진입 위험 대상 ∧ 모델이 안 봄 ∧ 실제 진입 |

| 칸 | 정의 |
|---|---|
| `measured_at`, `measured_date`, `item`, `case_type` | |
| `stack_key`, `region`, `facility`, `stack_no` | `stack_key`를 `|`로 나눈 값 (지역·사업장·배출구) |
| `model_id`, `slot` | 분류 슬롯 (못 봄이면 null) |
| `stage`, `rule` | 그 회차 판정 단계·규칙 |
| `ratio_pct` | 기준 시각 비율 |
| `entry_prob_60m` | 확률 |
| `actual_ratio_30m`, `actual_ratio_60m` | 30·60분 뒤 실제 비율 |

- 사업장명은 공개 데이터(CleanSYS)라 현황판에 보여도 된다. 저장소(Public)에는 쓰지 않는다(검증 결과도 숫자만 적는다).

## 5. `ml.v_ops_stage` — 판정 분포

**단위**: `measured_at × item × stage`.

| 칸 | 정의 |
|---|---|
| `measured_at`, `measured_date`, `item`, `stage` | 단계: 정상·주의·경고·위험·초과·판단 보류 |
| `n` | 건수 |

- 판단 보류 비율 = 판단 보류 n ÷ 전체 n (Quick 계산 필드).
- 검증 기준: 15:30 칸(NOx+SOx 합) 판단 보류 1,480 · 정상 2,443 · 주의 94 · 경고 51 · 위험 11 · 초과 2.

## 6. `ml.v_ops_run` — 실행

**단위**: `ml.run` 한 행(같은 칸을 다시 돌린 실행도 각각 한 행).

| 칸 | 정의 |
|---|---|
| `run_id`, `as_of`, `run_date` (`as_of::date`) | |
| `started_at`, `finished_at` | timestamptz → KST 벽시계로 바꿔 보낸다 |
| `duration_s` | `finished_at − started_at` 초 |
| `invoke_ms` | `slots`의 슬롯별 `ms` 합 (호출 시간) |
| `n_slots_ok` | `slots` 중 `status = ok` 수 |
| `n_targets`, `n_eligible` | |
| `n_hold` | `stage_counts->>'판단 보류'` |
| `result`, `rules_version` | `ok` · `skipped_no_model` · `partial` |

- 기대 회차 대비 성공 회차(research R9): Quick에서 "예약 켜짐 기간" 매개변수 × 하루 48칸과 `distinct as_of`를 비교한다.

## 7. 계정 `tms_ops_reader`

| 항목 | 값 |
|---|---|
| 로그인 | 비밀번호(IAM 인증 아님, research R3). 비밀번호는 사람이 `ALTER ROLE`로 넣고 같은 값을 Secrets Manager 비밀에 넣는다 |
| 권한 | `USAGE ON SCHEMA ml`, 위 뷰 5개 `SELECT`만. 원본 테이블·다른 스키마 권한 없음 |
| 읽기 전용 강제 | `ALTER ROLE tms_ops_reader SET default_transaction_read_only = on` (권한이 실수로 늘어도 쓰기 실패, SC-003) |
| 연결 수 | `CONNECTION LIMIT 20` (011에서 5로 시작했으나 데이터셋 5개가 동시에 처음 가져오기를 하며 넘쳐 012에서 20으로 올림, 2026-12-02) |
| 만들기 | 마이그레이션은 `CREATE ROLE … LOGIN`만(비밀번호 없음 → 로그인 불가 상태로 시작) |

- 뷰는 마이그레이션 실행 계정(관리자) 소유라 원본 테이블 권한 없이 뷰만 읽을 수 있다.
- Quick 연결 요건: `pg_stats`·`pg_class`·`pg_namespace` 조회(PostgreSQL 기본 공개 권한으로 충분, required-permissions.html).

## 8. 수집·계약·에이전트·비용·연기 라이브 요약 (Athena, `tms_ops`)

수집 Lambda `tms-ops-collect`가 매일 쓰는 한 줄 JSON(research R12). 버킷 `smokestack-tms-ops-952900391026`, 경로 `ops/<테이블>/dt=YYYY-MM-DD/part.jsonl`, Glue DB `tms_ops`, 파티션 `dt`(프로젝션, `yyyy-MM-dd`). 날짜는 KST.

### `tms_ops.collect_daily` — 수집 누락률 (B)

| 칸 | 형 | 원본 (`report.json`) |
|---|---|---|
| `target_date` | date | `target_date_kst` |
| `expected` | int | `slots.expected` (48) |
| `missing_count` | int | `slots.missing_count` |
| `missing_rate` | double | `missing_count / expected` |
| `folders_in_day` | int | `folders_in_day` |
| `inspect_fail`, `meta_missing`, `raw_missing` | int | 같은 이름 |
| `generated_at` | string(ISO) | `generated_at` |
| `source_key` | string | 리포트 S3 키 |
| `source_outage_slots` | int | `slots.missing` 중 공단 쪽 장애 등록부(`services/ops-collect/source_outages.json`) 구간에 든 칸 (R14) |
| `ours_expected`, `ours_missing` | int | `expected`·`missing_count`에서 장애 칸을 뺀 값 |

- KPI: 수집 책임 누락률 ≤ 1%(AGENTS.md B 미션) = Σ`ours_missing` ÷ Σ`ours_expected`. 전체 누락률(Σ`missing_count` ÷ Σ`expected`)은 참고로 함께 보인다.

### `tms_ops.pipeline_run` — Silver·ML-ready·계약 검사 실행 (C)

| 칸 | 형 | 원본 (`silver2/_runs/<폴더>/*.json`) |
|---|---|---|
| `run_folder` | string | 폴더 이름: `ktms`, `ktms_ml_ready`, `ktms_ml_ready_check`, `ktms_synth`, `ktms_synth_ml_ready` |
| `kind` | string | `silver` · `ml_ready` · `check` (폴더에서) |
| `data_source` | string | `ktms` · `ktms_synth` (`table`·`expect_source`에서) |
| `table_name` | string | `table` |
| `result` | string | `result` (`succeeded`·`failed`·`passed`·`violated` 등 원본 값 그대로) |
| `range_start`, `range_end` | date | `range.start`, `range.end` |
| `row_count` | bigint | `rows` (Athena 키워드와 겹치지 않게 이름을 바꿈) |
| `duplicate_keys` | int | `duplicate_keys` (Silver만, 없으면 null) |
| `n_violations` | int | `violations` 길이 (검사만, 없으면 null) |
| `mode` | string | `mode` (검사: `observe`·`enforce`, 없으면 null) |
| `started_at`, `finished_at` | string(ISO) | 같은 이름 |
| `duration_s` | double | 두 시각 차 |
| `source_key` | string | 기록 S3 키 |

- `dt` = `started_at`의 KST 날짜.
- 검증: 12-01 실측 Silver 실행 `rows` 518,558·`duplicate_keys` 0, 합성 ML-ready 검사 `passed`·위반 0(T001 무렵 기록, 숫자만).

### `tms_ops.agent_daily` — 에이전트 (D)

| 칸 | 형 | 정의 (Logs Insights `/tms/app/agent`, `log_type = "activity"`, 그날 KST 00:00~24:00) |
|---|---|---|
| `activity_date` | date | KST 날짜 |
| `event` | string | `agent_ask`(질문 한 건) · `agent_guard`(가드 1·2차가 막거나 감지한 것) |
| `n` | int | 건수 |
| `n_blocked` | int | `agent_ask`의 `status = blocked` + `agent_guard`의 `action = BLOCKED` |
| `n_error` | int | `agent_ask`의 `status = error` |
| `latency_ms_avg`, `latency_ms_p95` | double | 필드 `ms`: `agent_ask`는 질문 한 건 처리 시간, `agent_guard`는 가드레일 처리 시간 |

- 칸 이름은 D 102 브랜치 `chat.py`(`_emit_ask_log`)·`guardrail.py`(`guard_log`)에서 확인했다(T044, 2026-12-02). 질문·답 문장은 읽지 않는다.
- 102가 배포되기 전에는 행이 없다. 14일이 지난 날짜는 다시 만들 수 없다.

### `tms_ops.cost_daily` — 비용 (A)

| 칸 | 형 | 정의 (비용 탐색기, 전날) |
|---|---|---|
| `cost_date` | date | 날짜(비용 탐색기 기준 UTC 날짜) |
| `service` | string | 서비스 이름 |
| `cost_usd` | double | `UnblendedCost`, 크레딧·환불 제외 |

- KPI: 월 누계 vs 예산 `tms-monthly`(월 $200), Quick 요금(체험 중 0).

### `tms_ops.sfn_run` — 상태 머신 실행 (A, R14)

| 칸 | 형 | 정의 (`states:ListExecutions`, 그날 KST에 시작한 실행) |
|---|---|---|
| `run_date` | date | 시작 날짜(KST) |
| `state_machine` | string | `tms-inference` · `tms-silver2-ktms` · `tms-dashboard-load` |
| `execution_name` | string | 실행 이름 |
| `status` | string | `SUCCEEDED` · `FAILED` · `TIMED_OUT` · `ABORTED` · `RUNNING` |
| `started_at`, `stopped_at` | string | KST `YYYY-MM-DD HH:MM:SS` (진행 중이면 `stopped_at` 없음) |
| `duration_s` | double | 끝난 실행의 소요 |
| `error` | string | 실패면 오류 이름만(`DescribeExecution.error`). 원인 문장은 남기지 않는다 |

- KPI: 실행 성공률 = SUCCEEDED ÷ 끝난 실행(RUNNING 제외) ≥ 99%, 실패 실행 0. AWS 실행 기록 보관 90일 안이면 다시 만들 수 있다.

### `tms_ops.smoke_live_daily` — 연기 라이브 카메라별 하루 (B, R16)

| 칸 | 형 | 정의 (그날 KST 00:00~24:00, 카메라는 SSM `smoke-live-cameras` 순서) |
|---|---|---|
| `live_date` | date | KST 날짜 |
| `camera`, `camera_name` | string | 카메라 ID(`kooks1` 등), 표시 이름 |
| `analysis_minutes` | int | 시계열 파일(`runs/<run>/series/<UTC 분>.jsonl`)이 있는 분의 수(run이 겹쳐도 한 번) |
| `runs` | int | 그날 시계열이 있는 run 수(작업자 재시작 횟수 + 1) |
| `events_confirmed` | int | 그날 확정된 경보 수(`smoke_event` 행 수) |
| `max_area` | double | 그 경보들의 `max_area`·`area_at_confirm` 중 최대(화면 대비 %). 경보가 없으면 null |
| `broadcast_s` | double | Σ `LiveInputTime`(1분) — IVS로 송출한 초 |
| `watched_broadcast_s` | double | 같은 1분에 `ConcurrentViews` 최대 ≥ 1인 분의 `LiveInputTime` 합 |
| `delivered_s` | double | Σ `LiveDeliveredTime`(5분) — 시청자에게 나간 초(여러 명이면 더해짐) |
| `peak_views` | int | 5분 칸 `ConcurrentViews` 최대 중 최대 |

- KPI: 송출 효율 = Σ`watched_broadcast_s` ÷ Σ`broadcast_s`(기간 합계로 계산, 날짜별 비율을 평균내지 않음). 목표 (안) ≥ 80%.

### `tms_ops.smoke_event` — 연기 라이브 경보 (B, R16)

| 칸 | 형 | 원본 (`smoke-live/<camera>/events/*.json`, 105 contracts/live-records.md) |
|---|---|---|
| `event_date` | date | `confirmed_at`의 KST 날짜 |
| `camera` | string | 경로의 카메라 |
| `event_id`, `run_id`, `state`, `ended_by` | string | 같은 이름 (`state`: `confirmed`·`ended`, 진행 중이면 `ended_by` 없음) |
| `start_at`, `confirmed_at`, `end_at` | timestamp | KST `YYYY-MM-DD HH:MM:SS` |
| `duration_s`, `area_at_confirm`, `max_area`, `mean_area` | double | 같은 이름(면적은 화면 대비 %) |
| `has_snapshot` | int | 사진이 있으면 1. 사진 경로·URL은 남기지 않는다 |

- 수집 시각(다음 날 10:00)에 아직 끝나지 않은 경보는 `confirmed`로 남는다. 다시 만들면 끝난 값으로 바뀐다.

### `tms_ops.smoke_viewers_5m` — 연기 라이브 5분 시청 (B, R16)

| 칸 | 형 | 정의 (CloudWatch `AWS/IVS`, 차원 `Channel`, 5분) |
|---|---|---|
| `view_date` | date | KST 날짜 |
| `camera` | string | 카메라 ID |
| `bucket_at` | timestamp | 5분 칸 시작(KST) |
| `views_max`, `views_avg` | int, double | `ConcurrentViews` 최대·평균 |
| `input_s`, `delivered_s` | double | `LiveInputTime`·`LiveDeliveredTime` 합 |

- 지표가 하나라도 있는 칸만 쓴다. 사람별 기록은 없다(IVS 지표는 수만 준다). 5분 지표는 63일 보관.
