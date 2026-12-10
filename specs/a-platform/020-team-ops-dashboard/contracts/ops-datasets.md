# Contract: 현황판 데이터셋 (DB 뷰 ↔ Quick 데이터셋)

현황판(A)이 읽는 DB 뷰의 이름·칸·의미는 이 문서가 약속이다. 뷰 칸을 바꾸면 Quick 데이터셋(Terraform `tms-ops-dashboard`)과 이 문서를 같이 고친다. 칸 정의는 [data-model.md](../data-model.md).

## 1. 연결

| 항목 | 값 |
|---|---|
| 데이터 소스 | Quick `RDS` 유형, 인스턴스 `tms-db`, DB `tms`, SSL 켬 |
| 인증 | Secrets Manager 비밀 `tms/ops-dashboard/db-reader` (`{"username": "tms_ops_reader", "password": …}`). 값은 사람이 넣는다 |
| 네트워크 | VPC 연결 `tms-ops-dashboard` (서브넷 `tms-db-a`·`tms-db-c`, 보안 그룹 `tms-quick`) |
| 계정 권한 | 아래 뷰 5개 `SELECT`만, 읽기 전용 트랜잭션 |

## 2. 데이터셋

| Quick 데이터셋 | 뷰 | 가져오기 | 갱신 | 증분 기준 칸 | 되돌아보기 |
|---|---|---|---|---|---|
| `ops-model-score` | `ml.v_ops_model_score` | SPICE | 증분 30분 | `measured_at` | 2일 |
| `ops-coverage` | `ml.v_ops_coverage` | SPICE | 증분 30분 | `measured_at` | 2일 |
| `ops-cases` | `ml.v_ops_cases` | SPICE | 증분 30분 | `measured_at` | 2일 |
| `ops-stage` | `ml.v_ops_stage` | SPICE | 증분 30분 | `measured_at` | 2일 |
| `ops-run` | `ml.v_ops_run` | SPICE | 증분 30분 | `as_of` | 2일 |

- 되돌아보기 2일: 기준 칸의 60분 뒤 실제 값이 늦게 들어와 채점이 바뀌고, 같은 칸을 다시 돌리면 판정이 덮어써지기 때문이다.
- 처음 한 번과 뷰 정의를 바꾼 뒤에는 전체 갱신을 한다.

## 3. 칸 형식 (데이터셋 입력 칸)

| 뷰 | 칸 (형) |
|---|---|
| `v_ops_model_score` | `measured_at` DATETIME, `measured_date` DATETIME, `item` STRING, `slot` STRING, `model_id` STRING, `threshold` DECIMAL, `n_pred` INTEGER, `tp` INTEGER, `tn` INTEGER, `fp` INTEGER, `fn` INTEGER, `unscored` INTEGER, `reg_n` INTEGER, `reg_abs_err_sum` DECIMAL |
| `v_ops_coverage` | `measured_at` DATETIME, `measured_date` DATETIME, `item` STRING, `reason` STRING, `n_entered` INTEGER, `n_caught` INTEGER |
| `v_ops_cases` | `measured_at` DATETIME, `measured_date` DATETIME, `item` STRING, `case_type` STRING, `stack_key` STRING, `region` STRING, `facility` STRING, `stack_no` STRING, `model_id` STRING, `slot` STRING, `stage` STRING, `rule` STRING, `ratio_pct` DECIMAL, `entry_prob_60m` DECIMAL, `actual_ratio_30m` DECIMAL, `actual_ratio_60m` DECIMAL |
| `v_ops_stage` | `measured_at` DATETIME, `measured_date` DATETIME, `item` STRING, `stage` STRING, `n` INTEGER |
| `v_ops_run` | `run_id` STRING, `as_of` DATETIME, `run_date` DATETIME, `started_at` DATETIME, `finished_at` DATETIME, `duration_s` DECIMAL, `invoke_ms` INTEGER, `n_slots_ok` INTEGER, `n_targets` INTEGER, `n_eligible` INTEGER, `n_hold` INTEGER, `result` STRING, `rules_version` STRING |

## 4. 고정 문자열 (화면 필터·색에 씀)

| 칸 | 값 |
|---|---|
| `item` | `nox`, `sox` |
| `slot` | `nox_clf`, `sox_clf`, `nox_reg`, `sox_reg` |
| `reason` | `모델이 봄`, `상태 이상`, `이력 부족`, `모델 없음` |
| `case_type` | `잡음`, `놓침`, `헛경보`, `못 봄` |
| `stage` | `정상`, `주의`, `경고`, `위험`, `초과`, `판단 보류` |
| `result` | `ok`, `skipped_no_model`, `partial` |

## 4-1. Athena 데이터셋 (수집·계약·에이전트·비용)

| 항목 | 값 |
|---|---|
| 데이터 소스 | Quick `ATHENA` 유형, 작업 그룹 `tms-ops`, 전용 역할 `tms-quick-athena` |
| 테이블 | `tms_ops.collect_daily` · `tms_ops.pipeline_run` · `tms_ops.agent_daily` · `tms_ops.cost_daily` · `tms_ops.sfn_run` · `tms_ops.smoke_live_daily` · `tms_ops.smoke_event` · `tms_ops.smoke_viewers_5m` (칸은 [data-model.md §8](../data-model.md)) |
| 쓰는 쪽 | 수집 Lambda `tms-ops-collect`만 (현황판 버킷 `ops/*`) |
| 가져오기 | SPICE, 매일 전체 갱신(수집 Lambda 10:00 KST 뒤, 11:00 KST) |

| Quick 데이터셋 | 테이블 | 탭 |
|---|---|---|
| `ops-collect` | `tms_ops.collect_daily` | 수집 |
| `ops-pipeline` | `tms_ops.pipeline_run` | 데이터 계약 |
| `ops-agent` | `tms_ops.agent_daily` | 에이전트 |
| `ops-cost` | `tms_ops.cost_daily` | A 플랫폼 |
| `ops-sfn` | `tms_ops.sfn_run` | A 플랫폼 (R14) |
| `ops-smoke` | `tms_ops.smoke_live_daily` | B 연기 라이브 (R16) |
| `ops-smoke-ev` | `tms_ops.smoke_event` | B 연기 라이브 (R16) |
| `ops-smoke-5m` | `tms_ops.smoke_viewers_5m` | B 연기 라이브 (R16) |

- JSONL 칸 이름·형을 바꾸면 Glue 테이블(Terraform)·데이터셋·이 문서를 같이 고친다.

## 5. KPI 목표 (현황판 카드, R14로 고침)

탭 순서는 A → B → C → D → E. 탭 맨 위 머리말에 하는 일·미션·KPI(정의·목표)를 적는다. 정의 코드: `services/ops-dashboard/definition/build.py`.

| 탭 | KPI | 정의 | 목표 | 정한 곳 |
|---|---|---|---|---|
| A | 파이프라인 실행 성공률 | 상태 머신 3개(tms-inference·tms-silver2-ktms·tms-dashboard-load)의 끝난 실행 중 SUCCEEDED | ≥ 99% | A |
| A | 실패 실행 | FAILED·TIMED_OUT·ABORTED 수 | 0 | A |
| A | 이번 달 비용 | 비용 탐색기, 크레딧 빼기 전 | ≤ $200 (예산 `tms-monthly`) | A |
| B | 누락률 (수집 책임) | (누락 − 공단 장애 칸) / (기대 − 공단 장애 칸) | ≤ 1% | AGENTS.md B 미션 |
| B · 연기 라이브 | 송출 효율 | 송출 초 중 그 1분에 시청자가 있던 초 (R16) | (안) ≥ 80% | **B 확정 필요** |
| C | 계약 검사 통과율 · Silver·ML-ready 성공률 | passed / 검사, succeeded / 만들기 | 100% | C |
| C | 중복 키 · 계약 위반 | 최대 중복 키, 위반 수 | 0 | C |
| D | 답변 오류율 · 응답 p95 | 질문 중 오류, 날짜별 p95 중 최대 | (안) ≤ 2% · ≤ 10초 | **D 확정 필요** |
| E | NOx 재현율 · 정밀도 · 회차당 헛경보 | 기간 합계 | (안) ≥ 70% · ≥ 20% · ≤ 20 | **E 확정 필요** |

목표는 KPI 카드 부제와 추이 그래프의 목표 기준선으로 보인다(카드 조건부 색은 Quick 제약으로 쓰지 않음, R14). (안)은 담당이 확정하면 build.py의 숫자만 바꾼다.

