# 메달리온 아키텍처 — Bronze · Silver · Gold

> 측정값 하나의 여정을 층으로 나누면 이렇다. 층마다 "누가 쓰고, 지워도 되는지, 다시 만들 수 있는지"가 다르다.

## 한눈에

| 층 | 무엇 | 위치 | 쓰는 주체 | 지워도 되나 | 다시 만들 수 있나 |
|---|---|---|---|---|---|
| **Bronze** | 받은 그대로의 원본 | `tms_cleansys/`(국내, gzip 원문 + 메타 + `_SUCCESS`), `bronze2/tw_cems/`(대만 JSONL), `tms_synthetic_train_v2/`(합성) | 수집 Lambda·합성 적재 Lambda만 | **안 됨** (수명 주기 규칙 없음) | **불가** — 공개 API에 과거 조회가 없다 |
| **Silver** | 정제·계약된 표 | `silver2/` = `tms_silver2.*` (대만 Parquet, 국내·합성 Iceberg) — 정제 표 + `_ml_ready` 피처·라벨 표 | Glue 잡(C의 규칙, A의 실행) | 됨 | 됨 — Bronze에서 다시 계산 |
| **Gold** | 판정·서비스용 결과 | 추론 버킷 `gold/features/`·`gold/predictions/`·`gold/decisions/` | 추론 Step Functions | features만 90일 뒤 삭제, **decisions는 정본이라 보존** | features 됨, 판정은 그 시점 모델 결과라 정본으로 보존 |
| (서빙 복사본) | 화면·에이전트가 빨리 읽는 사본 | RDS `obs`·`ref`·`ml`·`app` | 적재·추론 Lambda | 됨 | 됨 — `backfill` |
| (분석 사본) | 탐색용 | EDA 버킷 Parquet → Athena | 1회 변환 Glue | 됨 | 됨 |

## 층마다 지킨 규칙

### Bronze — 원본 불변 (원칙 I, 협상 불가)
- 고치지 않고, 지우지 않고, 덮어쓰지 않는다. 쓰기 권한은 수집 주체만.
- **확정 표지 `_SUCCESS`**: 원문 점검을 통과한 폴더에만 마지막에 씀. 읽는 쪽은 표지 있는 폴더만 (spec 007).
- 원본이 틀렸으면 고치지 않고 **새 경로에 나란히**: `bronze/` → `bronze2/`, `silver/` → `silver2/` (spec 006).

### Bronze를 원본 그대로 둔 이유 — 대만 재수집 사례
- 처음 받은 대만 원본(v1)은 웹 미리보기로 내려받으면서 중복 3,432,371줄이 섞여 있었다.
- 원본을 받은 그대로 따로 두었기 때문에, 다시 받은 원본(`bronze2/`, 11-10)으로 Silver를 **나란히** 다시 만들고(`silver2/`) 둘을 비교할 수 있었다 → 학습 가능 행 +43.6%, 양성 +35.5%.
- 비교가 끝난 뒤 옛 v1 원본·Silver는 비용 때문에 정리했다. 공식은 `bronze2 → silver2`.
- 국내 CleanSYS 장애(11-27 ~ 11-30)도 Bronze 메타(응답 행 수·해시·실행 시각)가 남아 있어서 "우리 탓이 아니라 원천이 비었다"를 증명할 수 있었다 → [21](21-observability.md).

### Silver — 같은 약속(계약)
- 출처가 다르면 표를 섞지 않음(`tw_cems`, `ktms`, `ktms_synth`). 합성은 학습에만.
- 정제 표와 `_ml_ready`(22개 피처 + 라벨 + 적격성 + 버전 열)를 같은 층에 둠. 학습과 추론이 **같은 피처 함수**(`to_inference_features`)를 씀.
- 국내는 Iceberg — 매일 날짜 범위만 원자적으로 교체, 스냅샷 ID로 학습 재현 ([05](05-silver-contract.md)).
- 측정값 없는 칸은 0이 아니라 null + 상태 번호.

### Gold — 판정은 정본으로
- 모델 응답(`predictions`)과 최종 판정(`decisions`)을 나눠 저장. 판정은 모델이 아니라 규칙 파일(rules.json v2)이 함 ([08](08-inference.md)).
- RDS `ml`은 복사본. 화면은 RDS, 정본은 S3.

## 층을 건너뛴 곳 (그리고 이유)

| 경로 | 건너뜀 | 이유 |
|---|---|---|
| Bronze → RDS `obs` (30분) | Silver를 거치지 않음 | Silver는 하루 단위라 대시보드가 하루 늦었다(7차 멘토 11-19). 대신 **C의 Silver 규칙 코드를 그대로 import** → 숫자는 Silver와 같다 (spec 012) |
| 대만 JSONL → EDA Parquet | Silver 이전의 탐색용 사본 | 낯선 도메인을 1주 안에 보려고 원본을 그대로 SQL로 보게 함 (0장). **재수집 전 v1 원본으로 만들었음**(Parquet 작성 11-05~06, 재수집본 업로드 11-10) → 탐색용이라 그대로 두고, 학습·분석의 공식 숫자는 `silver2` 기준 |

## 📌 그림
- 메달리온 한 장: 원천 3개(CleanSYS·대만 CEMS·합성) → Bronze → Silver(정제·ML-ready) → Gold(판정) → RDS → 화면·에이전트, 옆으로 EDA·대시보드 직행 경로
- §2 통합 아키텍처 위에 층 이름(Bronze·Silver·Gold)을 띠로 표시하는 방식도 가능
