# 2장 — Silver·ML-ready·계약: 모두가 같은 약속으로 (C·A)

C 미션: "모두가 같은 약속(계약)으로 데이터를 읽고 쓰게 한다". C가 정제 규칙(코드)을, A가 클라우드 실행(Glue·Iceberg·Step Functions)을 맡았다. **A는 C 코드를 import만 하고 고치지 않는다.**

## 테이블

| 테이블 | 출처 | 형식 | 갱신 |
|---|---|---|---|
| `tms_silver2.tw_cems` | 대만 CEMS 재수집 원본 | Parquet `year=/month=` | 1회(36개월) |
| `tms_silver2.tw_cems_ml_ready` | 〃 | Parquet | 1회 |
| `tms_silver2.ktms` | 국내 CleanSYS | **Iceberg** (KST 측정일 숨은 파티션) | 매일 |
| `tms_silver2.ktms_ml_ready` | 〃 | Iceberg | 매일 |
| `tms_silver2.ktms_synth`, `_ml_ready` | 학습용 합성 | Iceberg | 매일 (같은 잡) |

이름 규칙: `<출처>[_<용도>]`, 출처가 다르면 섞지 않음, 합성은 학습에만(`data_source='ktms_synth'`로 거름).

## ML-ready 계약 (E 이슈 #20 기준)

- 35개 열. 모델 입력은 **22개 피처** — 절대 농도가 아니라 **기준대비율과 상승 추세**를 학습.
  - 현재 비율 `ratio_pct`, `headroom_pct`
  - 지연값 30·60·90·120·150분 (현재 포함 6슬롯)
  - 변화량 30·60분, 가속도, 1·3시간 이동 평균·표준편차·최대·범위, 3시간 기울기·상승 횟수
  - 시간 `hour_sin/cos`, `month_sin/cos`, `day_of_week`
- 라벨: 분류 `label_entry_60m`(현재 <90%에서 +30/+60분 안에 ≥90% 진입), 회귀 `label_ratio_60m`(정확히 60분 뒤 %, 100% 초과도 보존).
- 적격성: `classification_eligible`, `regression_eligible`, 기준치 변경 구간을 가로지르는 행 제외(적격 v2, PR #34), 부분 이력 `partial_history_usable`(spec 202, PR #88 — SOx는 일부 과거 슬롯이 NaN이어도 허용).
- 버전 열: `feature_version`, `label_version`, `quality_policy_version`.
- 추론용 피처 함수 `to_inference_features`(PR #61) — 학습과 같은 규칙으로 추론 피처를 만듦.

## 데이터가 줄어드는 길 (대만)

| 단계 | 크기 | 무엇을 했나 |
|---|---|---|
| 원본 JSONL (`bronze2/`, 재수집본) | 약 85GB, 159.72M줄 | 15분 세로 형식 그대로 |
| (참고) EDA Parquet | 4.9GB (36개월) | v1 원본을 열 저장·압축한 탐색용 사본 (0장) |
| Silver (`silver2`) | 80,381,988행 (정상 `ok` 25,854,851) | 유효 코드(NA10·NA11)·중복 제거·30분 평균·기준대비율 |
| ML-ready (`silver2`) | 18,436,379행 → 분류 학습 가능 14,158,991 (양성 181,231) | 22개 피처 + 라벨 + 적격성 |

## 흐름

| spec / PR | 날짜 | 내용 |
|---|---|---|
| C 201 / #17·19·24·25 | 11-06~09 | 대만 Silver 정제(pandas) → Spark/Glue 이식. 되돌림·재머지 반복(#21·22·26) 📌 이유 C 확인 |
| A 004 / #31 | 11-10 | 36개월 원본 → Glue Silver |
| A 005·006 / #37 | 11-10 | ML-ready Spark 이식 + 재수집 비교(`silver2`) |
| A 008 / #59 | 11-18 | K-TMS Silver·ML-ready **매일**: Glue 5.0 + Iceberg + Step Functions + 계약 검사 Lambda + SNS + DLQ |
| A 010 | 11-17 | ML-ready 계약 검사 단계 |
| C 202·203 / #88·89 | 11-27 | 부분 이력 열, CO·HCl·TSP 행 추가 |

## 결정

- **Silver는 거르지 않고 표시만 한다** (노션 C silver_columns): 모든 항목·상태를 30분 칸으로 바꾸고 못 쓰는 이유를 `status`(ok·partial·not_monitored·other_code·invalid)로 남김. 보간·복사·0 대체 없음. 모델이 쓸 행을 고르는 건 ML-ready의 `*_eligible`. → 쓰는 범위를 넓힐 때 Silver를 다시 만들 필요가 없다(`other_code`도 값은 보존).
- **기준치가 바뀐 구간은 학습에서 뺀다** (policy v2): 농도는 그대로인데 기준이 100→50이 되면 비율이 2배로 뛴 것처럼 보임. 한 행의 창(과거 150분~미래 60분) 안에 기준치가 둘 이상이면 분류·회귀 적격을 끔. 처음엔 "이웃 두 칸"만 봐서 빈 칸 너머의 변경을 놓쳤고 리뷰에서 잡혀 보완.
- **음수·극단값은 일단 그대로**: 테스트 학습에서 상위 0.1% 행이 회귀 제곱오차의 28.9%를 차지한 걸 확인했지만, 실제 배출인지 측정 이상인지 근거 없이 자르지 않기로 함.
- **빈 칸을 건너뛰지 않는다**: Spark `lag()`는 바로 앞 행을 가져와 빈 칸이 있으면 엉뚱한 값을 씀 → 30분 칸 번호 위에서 범위 윈도우(`rangeBetween`)로 "정확히 N분 전"을 계산. (노션 A 대만 silver2)
- **중복 결함은 크기로 안 보였다**: 옛 원본과 재수집본은 파일 크기·줄 수(1억 5,972만 줄)가 거의 같았는데, 줄 단위로 비교하니 343만 줄(달마다 1.3~2.7%)이 옛 쪽에선 이미 받은 줄의 중복이었음. 옛 `ok` 값은 하나도 안 바뀌었고 `partial`이 −74%. `ok`는 4.5%만 늘었는데 학습 행은 43.6% 늘어난 이유 = 피처 6칸 + 정답 2칸이 다 있어야 해서 빈 칸 하나가 앞뒤 최대 8행의 자격을 없앴기 때문.
- **TW CEMS는 Parquet, K-TMS는 Iceberg**: 매일 최근 N일을 다시 계산해 덮어써야 하는 표는 Iceberg(스냅샷·버전 고정), 한 번 만들고 끝나는 표는 Parquet.
- **왜 Iceberg (spec 008 research R4·R5)**:
  - 국내는 매일 최근 며칠을 **다시 계산해 그 날짜만 교체**한다. Iceberg는 `overwrite(날짜 범위 조건)` 한 번이 원자적 커밋 → 쓰는 중에도 읽는 쪽은 직전 버전을 본다. 그냥 Parquet 폴더면 지우고 쓰는 사이 반쯤 빈 표가 보인다.
  - 숨은 날짜 파티션 `days(측정 시각)` — 읽는 쪽이 파티션 열을 몰라도 된다. 하루 교체에 맞춰 일 단위(월 단위면 하루 고칠 때 한 달치를 다시 써야 해 기각).
  - **스냅샷 = 버전 고정**: E는 학습 때 스냅샷 ID를 적어 두고(`FOR VERSION AS OF`) 같은 데이터로 재현한다. 스냅샷 요약에 `job_run_id`·범위를 남김.
  - 동적 파티션 덮어쓰기는 결과 0행인 날을 비우지 못해 범위 조건 교체를 택함. 잡마다 동시 실행 1, 겹치면 Step Functions가 재시도, 그래도 겹치면 Iceberg 커밋 충돌 검사가 막음.
  - 시각은 시간대 없는 `timestamp`(KST 벽시계) — Spark 세션 시간대가 달라도 값이 안 바뀜. Parquet 압축 zstd.
- **Iceberg는 카탈로그로만 읽는다** — `data/`에 지난 버전 파일이 남아 직접 읽으면 행이 중복된다. E도 Athena + `FOR VERSION AS OF <snapshot>`로 고정해 읽음.
- 테이블은 Terraform이 아니라 **잡의 DDL**이 만든다 (Iceberg가 커밋마다 카탈로그 값을 바꾸므로).
- `_SUCCESS` 있는 실행만 Silver 입력 (PR #45).
- Spark 버전: TW EDA는 Glue 6.0(Spark 4.1.1), Silver는 Glue 5.0(Spark 3.5.4 — C의 로컬 검증 환경과 맞춤, pandas 2.2.3·numpy<2).

## 숫자

| 숫자 | 값 | 출처·기준일 |
|---|---|---|
| 대만 원본 | 재수집본 JSONL **약 85GB**(84.9GiB = 91,203,795,651바이트, 37개 객체), 159.72M줄 | A 포트폴리오 12-04 / S3 12-10 |
| 대만 Silver | **80,381,988행**(silver2), 36개월 약 18분(월당 86~201초), Glue 비용 약 $3.7 | 노션 A 대만 silver2 |
| 대만 ML-ready | **18,436,379행**, pandas와 35열 비교 전부 일치(30열 완전 일치, 5열은 부동소수점 순서 차이 최대 6e-06) | 같음 |
| (참고) 옛 원본 기준 | Silver 80,359,440 / ML-ready 17,643,361 — 중복 결함이 있는 `bronze/` 기준이라 안 씀 | 같음 |
| 양성 행 vs 사건 | 양성 181,231행 = 연속 양성을 묶으면 **103,070건**. 평가 때 둘을 같이 보고 | 노션 C ml_ready_columns |
| NOx / SO₂ 양성률 | 분류 7,861,136행 중 1.84% / 6,297,855행 중 0.58% | 같음 |
| K-TMS ML-ready | 약 172만 행, 학습 가능 116만, 양성 4,655 (11-13 기준, 양성률 약 0.4%) | 노션 A K-TMS 학습 데이터 |
| 계약 검사 | 첫 실행 278,677행(2일치) 66초, 메모리 866MB/2048MB | 같음 |
| 중복 제거 효과 | 중복 3,432,371줄 → 부분 이력 −74%, 학습 가능 행 +43.6%, 양성 +35.5% | A 포트폴리오 |
| K-TMS 백필 | 3,304,429행 일치 | A 포트폴리오 |
| Silver 용량 | `silver2/` 1,176개 객체 **3.79GB** (옛 `silver/` 2.36GB는 쓰지 않음) | S3 12-10 |
| 7일 관측(12-02~08) | NOx 941,380행 / SOx 391,913 / TSP 385,182 / HCl 321,493 / CO 166,149 / NH3 5,288 / HF 2,969 | spec 023 Athena |

📌 그림: Silver 파이프라인 (Step Functions: Glue Silver → Glue ML-ready → 계약 검사 Lambda → SNS, DLQ)
