# Smokestack Guard — 굴뚝 TMS 데이터 파이프라인 · AI 사전 경고

> 전국 굴뚝의 30분 측정값을 **빠짐없이 모으고**, 배출허용기준에 가까워지는 배출구를 **1시간 먼저 알리고**, **근거와 함께 설명**합니다.

부트캠프 기업연계 최종 프로젝트 · 5인 팀 · 2026-10-28 ~ 12-17 (7주) · AWS 서울 리전 단일 계정

| 놓친 데이터 | 측정 → 화면 | 파이프라인 안정성 | 데이터 규모 | 비용 |
|---|---|---|---|---|
| 책임 누락률 **0.53%** (목표 1% 이하) | 약 **23분** | 수집 **5,458회 오류 0** · 30분 흐름 성공률 **99.7~99.9%** | 대만 원본 **159.7M줄** · 국내 관측 **1,144만 행** | 38일 **$320** — 파이프라인은 1할 미만 |

📌 대표 화면 GIF (관제 지도 → 굴뚝 상세 → AI 경고 → 에이전트 질문)

---

## 목차

1. [왜 만들었나](#1-왜-만들었나)
2. [아키텍처](#2-아키텍처)
3. [측정값 하나의 여정](#3-측정값-하나의-여정)
   - [0. 낯선 도메인](#0-낯선-도메인--학습할-과거가-없었다) · [1. 수집](#1-수집bronze--놓친-데이터는-다시-못-받는다) · [2. Silver](#2-silverml-ready--모두가-같은-약속으로) · [3. 모델](#3-모델--같은-조건에서-정직하게-비교한다) · [4. 판정](#4-추론판정--모델은-예측만-판정은-규칙-파일이) · [5. 서빙](#5-서빙--결과를-보이게) · [6. 에이전트](#6-에이전트ragguardrail--설명되게) · [7. 연기 CCTV](#7-연기-cctv--숫자-밖의-굴뚝) · [8. 운영](#8-운영--잘-돌고-있는지-숫자로-본다)
4. [기술 선택과 트레이드오프](#4-기술-선택과-트레이드오프)
5. [장애와 트러블슈팅](#5-장애와-트러블슈팅)
6. [데이터 엔지니어링 원칙](#6-데이터-엔지니어링-원칙)
7. [기술 스택](#7-기술-스택)
8. [팀과 일하는 방식](#8-팀과-일하는-방식)
9. [회고와 한계](#9-회고와-한계)
10. [화면](#10-화면)

---

## 1. 왜 만들었나

한국환경공단 굴뚝자동측정기기(CleanSYS) 공개 API는 전국 굴뚝의 30분 측정값을 보여 줍니다. 그런데 운영 데이터로 쓰기에는 세 군데가 비어 있습니다.

| 빈자리 | 공개 API | 우리가 채운 것 |
|---|---|---|
| **과거가 없다** | 최근 30분 값 하나뿐, 과거 조회 없음 | 10분마다 전체 스냅샷을 S3에 원문 그대로 보존 |
| **해석이 없다** | 숫자가 문자열이고, "보수중"·"미수신" 같은 상태가 값 칸에 섞임 | 값과 상태를 나눈 데이터 계약, 기준대비율(%), 결측은 0이 아니라 `null` + 상태 번호 |
| **예고가 없다** | 기준을 넘은 뒤에야 보임 | 60분 안에 기준 90%에 들어설지 예측하는 모델 + 규칙 기반 판정 |

배출허용기준은 **사업장·물질마다 다릅니다.** 같은 40ppm이 어떤 굴뚝에선 안전하고 어떤 굴뚝에선 초과입니다. 그래서 이 프로젝트는 농도가 아니라 **기준대비율(측정값 ÷ 그 시점의 기준값)** 하나로 모든 굴뚝을 같은 눈금에 올립니다.

> **가장 중요한 제약: 놓친 데이터는 다시 받을 수 없습니다.** 공개 API에 과거 조회가 없으므로, 수집 공백을 만드는 변경이 이 시스템에서 가장 위험한 변경입니다. 모든 설계 결정이 이 문장에서 출발합니다.

---

## 2. 아키텍처

📌 **그림 1 · 통합 아키텍처** — `docs/assets/architecture.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```mermaid
flowchart LR
  subgraph SRC[원천]
    K[CleanSYS 공개 API<br/>전국 30분 값]
    T[대만 CEMS<br/>36개월 15분 값]
    SY[학습용 합성 생성기]
  end

  subgraph BR[Bronze · 원본 불변]
    B1[(S3 tms_cleansys<br/>gzip 원문 + _SUCCESS)]
    B2[(S3 bronze2/tw_cems)]
    B3[(S3 합성 원본)]
  end

  subgraph SV[Silver · 데이터 계약]
    S1[(Iceberg ktms / ktms_ml_ready)]
    S2[(Parquet tw_cems / ml_ready)]
  end

  subgraph GD[Gold · 판정 정본]
    G1[(S3 gold/decisions)]
  end

  K -- Lambda 10분 --> B1
  T -- 1회 적재 --> B2
  SY -- Lambda 30분 + SQS DLQ --> B3
  B1 & B3 -- Glue + Step Functions 매일 03:00 --> S1
  B2 -- Glue 1회 --> S2
  S1 & S2 -- 학습 --> SM[SageMaker 학습]
  B1 -- Step Functions 30분<br/>Silver 규칙 그대로 --> RDS[(RDS PostgreSQL<br/>서빙 복사본)]
  RDS -- 피처 --> INF[추론 Step Functions 30분<br/>SageMaker 서버리스 + rules.json]
  SM -. 승인 모델 .-> INF
  INF --> G1 --> RDS
  RDS --> API[FastAPI · EC2 ASG + ALB] --> WEB[React 관제 화면]
  RDS --> AG[에이전트 '모키'<br/>Bedrock Haiku + KB + Guardrails] --> WEB
  CAM[공장 라이브 영상] --> W[로컬 YOLO 작업자] --> IVS[Amazon IVS] --> WEB
```

### 메달리온 — 층마다 규칙이 다르다

| 층 | 무엇 | 쓰는 주체 | 지워도 되나 | 다시 만들 수 있나 |
|---|---|---|---|---|
| **Bronze** | 받은 그대로의 원본 | 수집·적재 Lambda만 | **안 됨** (수명 주기 규칙 없음) | **불가** — 과거 조회가 없음 |
| **Silver** | 계약된 정제 표 + 피처·라벨 표 | Glue 잡 | 됨 | 됨 — Bronze에서 재계산 |
| **Gold** | 모델 응답·최종 판정 | 추론 Step Functions | 피처만 90일 뒤 삭제, **판정은 보존** | 판정은 그 시점 모델 결과라 정본 |
| 서빙 복사본 | 화면·에이전트용 RDS | 적재·추론 Lambda | 됨 | 됨 — `backfill` 명령 |

**층을 일부러 건너뛴 곳이 하나 있습니다.** 국내 Silver는 하루 단위라 대시보드가 하루 늦었습니다. 그래서 Bronze에서 RDS로 30분마다 바로 적재하는 경로를 따로 두되, **Silver의 정제 코드를 그대로 import** 해서 숫자는 Silver와 같게 했습니다(검증: 같은 날 행 수·상태 수·값 합계 일치).

---

## 3. 측정값 하나의 여정

굴뚝 하나의 30분 값이 수집 → 정제 → 예측 → 판정 → 화면·설명까지 가는 길을 순서대로 따라갑니다.

### 0. 낯선 도메인 — 학습할 과거가 없었다

국내 데이터는 막 모으기 시작해서 학습에 쓸 과거가 없었습니다. 그래서 다른 나라의 굴뚝부터 공부했습니다.

**첫 시도: 미국 EPA → 1주 만에 접음**

| 문제 | 내용 |
|---|---|
| 단위가 다름 | EPA는 배출률(lbs/mmBtu), 국내는 농도(ppm) |
| 법적 기준이 없음 | 행마다 허용기준이 없어 대리 기준을 만들어야 함 |
| 라벨 뜻이 달라짐 | "기준의 90% 진입"이 EPA에선 다른 의미가 되어 우회 단계가 계속 늘어남 |

**대만 CEMS로 전환** — 단위가 ppm으로 같고, **행마다 배출허용기준(Std)이 있어** 기준대비율을 바로 계산할 수 있으며, 건조·표준산소 보정이 끝난 값입니다. 상태 코드(Code2)의 `NA11`은 "기준 초과"라서 이상치로 버리면 정작 잡아야 할 사건이 사라진다는 것도 EDA에서 확인했습니다.

**팀 분석 환경** — 팀 5명이 85GB JSONL을 각자 내려받지 않도록, Glue로 한 번 변환해 Athena에서 SQL로 보게 했습니다.

📌 **그림 3 · Athena EDA (JSONL → Glue → Parquet → 카탈로그 → Athena)** — `docs/assets/eda.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
대만 원본 JSONL 약 85GB (36개월) ─ Glue Spark 1회 변환 ─▶ Parquet 4.9GB (약 1/18, 연·월 파티션) ─▶ Athena
```

- 변환 규칙: 스키마를 고정하지 않고 문자열 보존, **입력 줄 수 = 출력 행 수**(깨진 줄도 원문 열로 남김), 월 단위 덮어쓰기.
- Athena 요금은 읽은 바이트 기준이라 열 저장 + 파티션으로 조회 비용을 줄였습니다.

### 1. 수집·Bronze — 놓친 데이터는 다시 못 받는다

📌 **그림 2 · 수집·Bronze (Scheduler → Lambda → S3, SSM, 알람 → SNS)** — `docs/assets/collection.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
EventBridge Scheduler (10분, Asia/Seoul) ─▶ Lambda ─▶ CleanSYS 전체 스냅샷
   ├─ 원문 점검 (result_code · total_count · item_count)
   ├─ SHA-256이 바뀌었을 때만 gzip 원문 + meta 저장   (CleanSYS 갱신은 30분 → 약 1/3만 저장)
   ├─ manifest.json → _SUCCESS 를 마지막에           (읽는 쪽은 표지 있는 폴더만 완성본으로 봄)
   └─ 상태 파일: last_checked_at(매번) · last_changed_at(원천이 바뀐 때)
매일 누락률 리포트 Lambda ─▶ 전날 30분 슬롯 48개 점검 ─▶ SNS 메일
```

| 지표 | 값 |
|---|---|
| 실행 | **5,458회, 오류 0, 스로틀 0** (10-29 ~ 12-10) |
| 실행 시간 | p95 1.73초 / p99 1.88초 |
| 저장 | 스냅샷 1,825개, 원문 3.29GB → gzip 113.6MB (**29배**) |
| 누락률 (38일, 슬롯 1,824개) | 전체 7.51% 중 **128슬롯은 원천 장애** → **우리 책임 9/1,696 = 0.53%** |

설계 포인트

- **가장 단순한 경로에 가장 중요한 일을.** 처음 기획은 팀 PC Docker + Airflow였고 실제로 로컬 판도 만들었지만, 그 판이 스스로 남긴 한계가 "PC가 꺼진 시간은 수집 불가·복구 불가"와 "재시도가 같은 실행 폴더를 덮어쓸 수 있음"이었습니다. 서버리스 함수 하나로 옮기고, 업로드 체크섬·3회 재시도·확정 표지로 두 문제를 막았습니다.
- **"수집 중단"과 "원천 갱신 없음"을 구분합니다.** 실행 시각은 매번, 원천이 바뀐 시각은 바뀔 때만 기록합니다. 이 구분이 아래 [CleanSYS 3일 장애](#5-장애와-트러블슈팅)를 잡았습니다.
- **원본 버킷에는 수명 주기 규칙이 없고**, 쓰기 권한은 수집 주체에만 있습니다. API 키는 SSM SecureString에 사람이 등록하고, Terraform은 파라미터 **이름**만 참조합니다(상태 파일에 평문이 남지 않게).

### 2. Silver·ML-ready — 모두가 같은 약속으로

**Silver는 거르지 않고 표시만 합니다.** 모든 물질·모든 상태를 30분 칸으로 바꾸고, 못 쓰는 이유를 `status`로 남깁니다. 어떤 행을 학습에 쓸지는 ML-ready의 `*_eligible`이 정합니다. 그래서 쓰는 범위를 넓혀도 Silver를 다시 만들 필요가 없습니다.

📌 **그림 4 · Silver 매일 갱신 (Step Functions: Glue → ML-ready → 계약 검사 → SNS)** — `docs/assets/silver-daily.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

| 표 | 형식 | 갱신 | 한 행 |
|---|---|---|---|
| `tms_silver2.tw_cems` / `_ml_ready` | Parquet | 1회 (36개월) | 굴뚝 × 물질 × 30분 |
| `tms_silver2.ktms` / `_ml_ready` | **Iceberg** | 매일 03:00, 최근 2일 재계산 | 〃 |
| `tms_silver2.ktms_synth` / `_ml_ready` | Iceberg | 매일 03:30 | 〃 (학습 전용) |

ML-ready는 22개 피처(현재 비율, 90%까지 여유, 30~150분 전 값, 변화량, 1·3시간 이동 통계, 기울기, 시간 sin/cos) + 라벨 2개(60분 안 90% 진입 / 정확히 60분 뒤 비율) + 적격성·버전 열입니다.

정제 규칙에서 공들인 것

- **보간·복사·0 대체 없음.** 15분 값 두 개가 모두 있을 때만 30분 평균을 냅니다.
- **빈 칸을 건너뛰지 않습니다.** Spark `lag()`는 바로 앞 행을 가져오므로, 중간에 빈 칸이 있으면 "30분 전" 자리에 1시간 전 값이 들어갑니다. 30분 칸 번호 위에서 범위 윈도우(`rangeBetween`)로 "정확히 N분 전"을 계산했습니다.
- **기준치가 바뀐 구간은 학습에서 뺍니다.** 농도는 그대로인데 기준이 100→50이 되면 비율이 두 배로 뛴 것처럼 보입니다. 한 행의 창(과거 150분 ~ 미래 60분) 안에 기준치가 둘 이상이면 적격을 끕니다. 처음엔 "이웃한 두 칸"만 봐서 빈 칸 너머의 변경을 놓쳤고, 리뷰에서 잡혀 보완했습니다.
- **극단값은 근거 없이 자르지 않습니다.** 상위 0.1% 행이 회귀 제곱오차의 28.9%를 차지하는 걸 확인했지만, 실제 배출인지 측정 이상인지 근거가 없어 표시만 하고 남겼습니다.

**pandas가 기준, Spark가 따라간다.** 데이터 계약 담당이 pandas로 규칙을 만들고, 플랫폼 담당이 Spark로 옮긴 뒤 **18,436,379행 × 35열을 비교**했습니다. 30열은 완전히 같았고 5열은 부동소수점 계산 순서 차이(최대 6e-06)였습니다.

**왜 국내는 Iceberg인가**

- 매일 최근 이틀을 **다시 계산해 그 날짜만 교체**합니다. Iceberg의 범위 조건 덮어쓰기는 원자적 커밋이라, 쓰는 중에도 읽는 쪽은 직전 버전을 봅니다. 일반 Parquet 폴더라면 지우고 쓰는 사이에 반쯤 빈 표가 보입니다.
- **학습 재현.** 학습 담당은 스냅샷 ID로 `FOR VERSION AS OF`를 고정해 읽습니다. 계약 검사를 통과한 최신 스냅샷 ID는 매일 05:00 메일로 갑니다.
- 대가: `data/` 폴더에 지난 버전 파일이 남아 경로로 직접 읽으면 행이 중복됩니다 → **카탈로그로만 읽는다**는 규칙을 문서화했습니다. 테이블은 Terraform이 아니라 잡의 DDL이 만듭니다(커밋마다 카탈로그 값이 바뀌므로).

**계약 검사** — 잡이 성공해도 결과가 약속(열·순서·버전 값·중복·피처/라벨 재계산)을 어기면 항목별로 메일이 갑니다. "성공했는데 틀린 결과"가 조용히 학습에 쓰이는 걸 막기 위해서입니다. 실제로 새 열과 새 물질 행이 들어온 날 위반 3건을 잡아냈습니다.

| 대만 데이터가 줄어드는 길 | 크기 |
|---|---|
| 원본 JSONL (재수집본) | 약 85GB, 159,720,000줄 |
| Silver | 80,381,988행 (정상 25,854,851) |
| ML-ready | 18,436,379행 → 분류 학습 가능 14,158,991행 |
| 양성 | 181,231행 = 연속 양성을 묶으면 **103,070건** (평가 때 행과 사건을 함께 봄) |

<details>
<summary><b>2.5 학습용 합성 데이터 — 시도했고, 측정해 보고 안 썼다</b></summary>

📌 **그림 5 · 합성 데이터 (로컬 Kafka·Spark / AWS Lambda → S3)** — `docs/assets/synthetic.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

국내 양성(진입 사건)은 전체의 약 0.4%뿐이었습니다. 수집 담당이 실측과 같은 폴더 모양·같은 확정 표지를 갖는 합성 생성기를 만들었습니다.

- **로컬**: 생성기 → Kafka → Spark → MinIO. 스트리밍 파이프라인을 직접 구성해 봄.
- **AWS**: Kafka 없이 예약 Lambda가 30분마다 그 슬롯을 생성해 바로 S3에 씁니다. 30분에 완성된 스냅샷 하나이고 **같은 입력이면 같은 바이트로 다시 만들 수 있어** 메시지 큐가 할 일이 없었습니다. 실패는 재시도 → SQS 실패 보관함 → 알람. 비용은 월 $10 안쪽(Kafka를 EC2에 상시로 두면 월 $35~40, MSK는 $100 이상 추정).
- 같은 생성기 코드를 두 경로가 import → 로컬 결과와 SHA-256 **바이트 일치**. gzip 헤더의 OS 바이트(Windows `0x0a` vs Linux `0xff`)까지 고정해야 했습니다.
- v2에서 하루 양성 수를 실측과 1:1로 맞춰 합친 양성률이 0.38% → 0.73%가 됐지만, **최종 모델은 국내 실측 단독이 더 좋았습니다.** 합성은 학습 보강 전용이고 평가에는 넣지 않습니다(`data_source = 'ktms_synth'`로 분리).
</details>

### 3. 모델 — 같은 조건에서 정직하게 비교한다

📌 **그림 6 · 모델 실험 흐름 (V1 → V2 → V4 → CatBoost)** — `docs/assets/model-experiments.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

| 문제 | 정의 |
|---|---|
| 분류 (경보 근거) | 지금 90% 미만인 굴뚝이 **30분 또는 60분 뒤 90% 이상**이 되는가 |
| 회귀 (참고값) | 정확히 60분 뒤 기준대비율(%) |

평가는 정확도가 아니라 PR-AUC, **F2**(놓치는 비용이 더 큼), 사건 단위 탐지율, 하루 오경보 묶음, 60분 선행 경고, 현재값 유지(Persistence) 대비 개선으로 봤습니다. 임계값은 Validation에서만 정하고 Test에 고정했습니다.

| 단계 | 데이터 | 결과·교훈 |
|---|---|---|
| V1 | 대만 단독, 시간순 24/6/6개월 | 대만 Test AP 0.311이 국내에선 0.174로 하락 |
| 임계값 진단 | 대만 Validation 120만 행 | 정밀도 30%면 NOx 재현율 55.9% → "임계값만으로는 안 된다" |
| V2 | 대만 + 국내 + 합성 | 기대 이하 |
| LSTM / 저농도 가중치 | | 소폭 상승 또는 정밀도 하락 → 미채택 |
| **V4** | **국내 실측 단독** | 가장 좋음 → 채택 |
| 알고리즘 비교 | XGBoost · LightGBM · CatBoost | **CatBoost** 분류 채택 |

**최종 운영 모델**

| 물질 | 분류 | 국내 Test | 회귀 (참고값) |
|---|---|---|---|
| NOx | CatBoost `N5.2-C` | P 21.0% / R 51.2% / F2 0.398 / AP 0.240, 사건 재현율 61.0% | LightGBM 변화량, Persistence 대비 +3.35% |
| SOx | CatBoost `S5.1-C` | P 20.2% / R 47.6% / F2 0.374 / AP 0.201 | CatBoost 직접, 기준선 미달 → 단계 판정에 안 씀 |

정직하게 적는 것: 반복 사용한 Test 기간은 "탐색 평가"로 구분하고 독립 검증이라 주장하지 않습니다. 회귀는 기준선을 겨우 넘거나 못 넘어서 경보 근거에서 뺐고, CO 모델은 오경보 부담으로 운영 미적용을 권장했습니다. 모델 설정 72개, 학습 64회, 평가 78회.

### 4. 추론·판정 — 모델은 예측만, 판정은 규칙 파일이

📌 **그림 7 · 추론 (Scheduler → Step Functions → Lambda → SageMaker → S3 gold · RDS)** — `docs/assets/inference.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
EventBridge Scheduler (매시 20·50분)
 └▶ Step Functions
     ① precheck  새 관측이 왔나? 없으면 1분 안에 종료
     ② features  RDS 관측 + Silver 피처 함수 그대로 → S3 gold/features
     ③ invoke    물질·슬롯별 SageMaker 서버리스 엔드포인트 병렬 호출 → gold/predictions
     ④ decide    rules.json → gold/decisions (정본)
     ⑤ save      RDS ml (복사본)   ※ RDS가 꺼져 있으면 이 단계만 건너뜀
 └▶ 단계가 오른 굴뚝 → SNS
```

**판정 규칙** (`services/tms-inference/rules.json`, 위에서부터 처음 맞는 것)

`판단 보류`(상태 이상·결측) → `초과` ≥100% → `위험` ≥90% → **`경고` (AI: 60분 안 진입 예측)** → `경고` ≥80% → `주의` ≥70% → `정상`

- 모델은 "진입하나?"만 답하고 **단계는 규칙 파일이 정합니다.** 모델을 바꿔도 판정 기준은 한 파일에서 보이고 리뷰됩니다.
- 추론이 실패해도 실측이 유효하면 실측으로 판정합니다. 분류 결과 누락은 `null`이지 "정상"이 아닙니다.
- 기준 시각은 실행 시각이 아니라 관측 시각입니다: 13:00 관측 → 13:20 추론 → 14:00까지 예측.

설계 포인트

- **학습·운영 피처 차이 0.** 추론 피처를 새로 짜지 않고 학습에 쓴 Silver 피처 함수를 import했습니다. 66,682칸을 비교해 차이 0.
- **Lambda를 나눈 기준이 비용이다.** 저장 단계만 VPC 안에 둡니다. 나머지까지 VPC에 넣으면 SageMaker·S3 호출에 NAT나 VPC 엔드포인트가 필요해 월 $15 이상이 더 듭니다. RDS 켜짐 확인·SNS·상태 기록은 Lambda 없이 상태 머신이 직접 합니다.
- **단계 사이엔 데이터 대신 S3 경로만** 넘깁니다(Step Functions 256KB 제한).
- 호출 4개 순차 45~49초 → **6개 병렬 27~28초**. 규칙 v2로 "판단 보류"가 1,455 → 881로 줄었습니다.
- **운영에서도 맞는가:** RDS 뷰가 판정 옆에 30·60분 뒤 실제 값을 붙입니다. 학습 라벨과 같은 정의라 운영 성능을 그대로 잽니다.

### 5. 서빙 — 결과를 보이게

📌 **그림 8 · 서빙 (Route 53 → CloudFront · ALB → EC2 → RDS)** — `docs/assets/serving.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
사용자 ─ Route 53 ─ CloudFront ─┬─ S3 (React 화면, OAC)
                                └─ ALB ─ EC2 Auto Scaling (API · 에이전트, Docker 이미지는 ECR)
                                            └─ RDS PostgreSQL 16 (ref · obs · ml · app)
로그인: Cognito(Google) + 초대 코드      배포: GitHub Actions → OIDC → ECR → SSM 이미지 태그
```

**RDS는 정본이 아니라 복사본입니다.** 정본은 S3이고 RDS는 `backfill` 명령으로 언제든 다시 만듭니다. 에이전트가 "전국 최고·평균·날짜별 값"을 물을 때마다 S3를 훑는 건 비용·지연 모두 맞지 않아 서빙용 DB를 뒀습니다.

- **측정값이 없으면 0이 아니라 `null` + 상태 번호.** 상태 문구가 온 칸이 진짜 0보다 많아서(NOx 기준 6배), 0으로 넣으면 평균이 틀어집니다.
- **굴뚝 키는 원본 이름 조합**(`시도|사업장|번호`). 사업장 코드는 이름 이력 표로 읽을 때 붙입니다. 매핑이 늦거나 틀려도 관측이 사라지지 않습니다.
- **최근 4시간 원본을 키 기준 UPSERT** → 늦게 오거나 정정된 값도 반영, 두 번 돌려도 바뀐 행 0(멱등).
- **시멘틱 레이어 뷰**: 화면·에이전트는 원본 표 대신 지표 정의가 고정된 뷰만 봅니다. 조회 코드가 조건을 빠뜨려도 틀린 값이 나오지 않습니다.

| 지표 | 값 |
|---|---|
| 관측 표 | **1,144만 행, 3.19GB** (물질 2종 → 7종 확장 후) |
| 조회 | 전국 55ms, 굴뚝 하나 0.1초, 화면 뷰 2.9초 → **80ms** |
| 30분 적재 | 1,056회 중 1,055회 성공, 중앙 8.9초 |
| 백필 41일 | 날짜 범위 3분할로 약 1시간 → **25분** |

**물질 7종으로 늘릴 때 화면을 느리게 하지 않기** — 관측 행이 1.66배가 되지만, 전국 48칸 관제 API는 주 물질(NOx·SOx)만 유지하고 나머지 5종은 굴뚝 하나를 열 때만 기본 키 앞부분으로 좁게 읽게 했습니다. 바꾸기 전에 응답 시간·크기·실행 계획을 기준선으로 먼저 재고 비교했습니다.

**비용을 구성으로 관리** — 시간당 요금 자원(NAT·ALB·RDS·EC2·배스천)은 스크립트 하나로 켜고 끕니다.

| 구성 | 하루 비용 | 내용 |
|---|---|---|
| off | 약 $0.05 | 시간당 요금 자원 0개 |
| dev | 약 $5 | NAT 1, 단일 AZ DB, 서버 각 1대 |
| demo | 약 $8 | NAT 2, Multi-AZ DB, 서버 각 2대 |

RDS는 끌 때 "중지"가 아니라 마지막 스냅샷을 남기고 삭제합니다 — 중지는 7일 뒤 자동으로 다시 켜지기 때문입니다.

### 6. 에이전트·RAG·Guardrail — 설명되게

화면은 정해진 질문에만 답합니다. "지난주 초과가 가장 많은 지역의 굴뚝 추이"나 "이 상황에 적용되는 법 조항"은 화면으로 못 합니다. 그래서 데이터·판정·법령을 도구로 묶은 에이전트 **'모키'** 를 만들었습니다.

📌 **그림 9 · 에이전트 흐름** — `docs/assets/agent.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
입력 ─ 정규식 1차(개인정보·욕설) ─ Bedrock Guardrails 2차 ─ Supervisor ─┬─ 데이터 Agent ─ RDS 시멘틱 뷰
                                                                    ├─ 판정 Agent ─ ml 판정·SHAP
                                                                    └─ 법령 Agent ─ Bedrock Knowledge Base
                                                         ▶ 모델은 도구와 칸만 고르고, 사용자가 보는 문장은 코드가 만든다
```

**기본 템플릿을 그대로 쓰지 않은 이유** (Haiku 4.5, 같은 15문항)

| | 직접 설계한 Supervisor | LangGraph 기본 Supervisor + ReAct |
|---|---|---|
| 정답 | 13/15 | 13/15 |
| 질문당 모델 호출 | **1.4회** | 5.7회 |
| 질문당 비용 | **$0.0051** | $0.020 |
| 응답 시간(중앙) | **1.8초** | 4.9초 |

- 나누기 전에는 한 번 호출에 규칙 3,586자 + 도구 설명 27,282자가 매번 실렸습니다. 분야 Agent는 각자 앞 프롬프트의 2~10%만 보냅니다.
- **"모델은 사용자에게 글을 쓰지 않는다"** — 운영 기록 147턴을 다시 읽고 정한 원칙입니다. 숫자·사업장 이름 환각을 구조적으로 막습니다.
- 사용자별 분당 10·하루 200 상한, 실패하면 모델 없이 고정 문장. 시험 1,913개, 카드 퍼징 2,093건.

📌 **그림 10 · 지식 기반 (PDF → md → S3 → Bedrock KB → OpenSearch)** — `docs/assets/rag.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

**RAG** — 법령·고시·업무편람 PDF를 로컬에서 md로 변환·검사한 뒤 올렸습니다(표·조문이 깨진 채 색인되는 걸 막고, 원본 PDF는 공개 저장소·버킷에 두지 않음). Bedrock Knowledge Base + Titan Embeddings V2 + OpenSearch. 문서 41개, 시험 질문 15/15.

**Guardrail 두 겹** — 정규식과 Bedrock Guardrails는 놓치는 것이 다릅니다. 시험 8/8·6/6, 대조군 오탐 0, 약 380ms. 정상 법령 질문("측정기기 비밀번호 변경 주기가 법령에 있나?")이 주제 정책에 막히는 사례를 찾아 차단 목록을 조정했습니다.

### 7. 연기 CCTV — 숫자 밖의 굴뚝

기획에 없던 장입니다. "연기 영상은 어디서 받나?"라는 질문에 실제 공장 라이브로 답했습니다.

| | Detection D05 | Segmentation S07 |
|---|---|---|
| 모델 | YOLO11n 640 | YOLO11n-seg 640 |
| 처음 보는 카메라 | mAP50 **0.661** | Mask mAP50 **0.715** |
| 연기 없는 2,005장 오경보 | **0.85%** | **0.80%** |

- 공개 산불 데이터(D-Fire)만으로는 굴뚝 mAP50이 0.107 → 공장 데이터(IJmond) 파인튜닝으로 0.538(5배). 연기 없는 이미지 300장을 넣어 오경보를 45.5% → 0.80%로.
- **채택 기준을 결과 보기 전에 적고**, 카메라·촬영일 단위로 나눠 누수를 막고, heldout은 한 번만 썼습니다.
- 실패도 남겼습니다: 360p 영상 619장을 직접 라벨링한 모델은 전부 실패(작은 연기가 "없음"으로 학습됨) → 라벨 해상도와 크기 분포를 맞춰야 한다는 교훈.

📌 **그림 11 · 연기 라이브 CCTV** — `docs/assets/smoke-live.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
공장 라이브(허가) ─▶ 로컬 작업자: 2fps · CPU 60ms/프레임 · 박스 그리기
   ├─ ffmpeg RTMPS ─▶ Amazon IVS 비공개 채널 3개 ─▶ 회원만 재생 (ES384 서명 토큰)
   └─ 경보·면적 시계열·살아 있음 신호 ─▶ S3 ─▶ API ─▶ CCTV 탭
```

AWS에서 영상 수신이 봇 확인으로 막혔을 때 프록시·쿠키 우회를 **하지 않고**, 로컬에서 받아 결과만 올리는 구조로 바꿨습니다. 영상은 저장하지 않고, 사진은 30일·시청 신호는 1일 뒤 지웁니다. 시연 첫날 카메라 3대, 확정 경보 220건.

### 8. 운영 — 잘 돌고 있는지 숫자로 본다

**역할별 미션을 KPI로** — 팀원마다 한 줄 미션이 있고, 그 미션이 달성되는지 운영 현황판(Amazon Quick)에서 매일 봅니다.

| 미션 | KPI |
|---|---|
| 놓친 데이터는 다시 못 받는다 | 일별 책임 누락률, 수집 공백 |
| 같은 약속으로 읽고 쓴다 | Silver 실행 결과, 계약 검사 통과·위반 |
| 끊김 없이 돈다 | 추론 실행 수·소요 시간, 판정 분포 |
| 규칙과 모델을 정직하게 비교한다 | 모델별 예측 vs **60분 뒤 실측**, 회차당 헛경보 |
| 보이게, 설명되게 | 에이전트 질문 수, 가드 차단 수, 응답 시간 |

📌 **그림 12 · 운영 현황판 + 로그 검색** — `docs/assets/ops.png` (AWS 아이콘 그림, 아래 텍스트 흐름도 위에 둠)

```
누락률 리포트 · Silver 실행 기록 · 에이전트 활동 · 비용 ─▶ 요약 수집 Lambda(매일) ─▶ S3 JSONL ─▶ Athena ┐
RDS 판정·에이전트 뷰 (읽기 전용 역할) ────────────────────────────────────────────────────────────────┴▶ Quick SPICE
```

- 계산은 Quick 안에서 하지 않고 수집 Lambda에서 → 현황판 숫자가 원천과 똑같습니다. 화면 정의도 콘솔 클릭이 아니라 코드로 배포합니다.
- 서비스 로그는 CloudWatch(원본, 14일) → 라우터 Lambda → Firehose → OpenSearch(검색 사본). 흩어진 로그 그룹 10여 개를 한 곳에서 보고, 상태 머신 실행 결과·수집 변경 회차·사용자 행동을 대시보드로 봅니다.

| 상태 머신 | 주기 | 실행 | 성공률 | 소요 (중앙 / p95) |
|---|---|---|---|---|
| 대시보드 적재 | 30분 | 1,056 | 99.9% | 8.9초 / 44.6초 |
| 추론 | 30분 | 361 | 99.7% | 142초 / 172초 |
| 국내 Silver | 매일 | 77 | 96.1% | 4.4분 / 8.0분 |

실패는 모두 그 흐름을 처음 올린 날이거나, 아래 장애에서 **의도대로 멈춘** 경우입니다.

**측정에서 화면까지 약 23분**

```
:00 측정 → CleanSYS 공개(+10분) → :10 수집 → :15 RDS 적재(9초) → :20 추론(2.4분) → 약 :23 화면·에이전트
```

---

## 4. 기술 선택과 트레이드오프

모든 선택은 "무엇을 버렸고, 그 대가로 무엇을 받아들였나"로 적었습니다.

| 영역 | 고른 것 | 버린 대안 | 고른 이유 | 받아들인 대가 |
|---|---|---|---|---|
| 수집 실행 | **Lambda 단독** (10분) | 팀 PC Docker + Airflow | 놓치면 끝인 데이터. PC는 꺼지고 복구 불가. 5,458회 오류 0 | 실행당 15분 제한, 상태 파일 경합 때문에 동시 실행 1로 묶음 |
| 원본 저장 | 해시가 바뀐 원문만 gzip + `_SUCCESS` | 매번 저장 / 파싱 후 저장 | 원본 불변, 저장 1/3, 완성 여부 판별 | 읽는 쪽 모두 표지 규칙을 지켜야 함 |
| 오케스트레이션 | **Step Functions + EventBridge Scheduler** | Airflow(EC2 + 메타데이터 DB), 관리형 Airflow(MWAA) | 파이프라인 3개 모두 정해진 시각에 짧게 끝남(대시보드 적재 :15·:45, 추론 :20·:50, Silver 매일 03:00·03:30). Airflow는 스케줄러·웹서버를 상시 켜 둬야 하고 그 자체가 새 장애점. Step Functions는 상태 전이당 과금(월 4,000회 무료) → 실측 11월 5,483회 $0.04, 12월 1~10일 10,648회 $0.18(추론 30분 실행 포함). Lambda·Glue·SageMaker·SNS를 연결 코드 없이 직접 호출 | 큰 데이터를 못 넘김(256KB) → S3 경로만 넘김. 파이프라인 간 의존은 센서 대신 시각을 어긋나게 잡아 맞춤(적재 :15 → 추론 :20). 백필 UI가 없어 `run_silver`·`backfill` 명령을 따로 둠 |
| 대량 처리 | **Glue 5.0 (Spark 3.5)** | EMR Serverless, EC2 위 Spark | Iceberg 내장(별도 패키징 없음), 서버 관리 없음. 36개월 18분·약 $3.7 | 잡 시작 지연, 로컬 검증 환경을 Spark 3.5에 맞춰야 함 |
| 국내 표 형식 | **Iceberg** | Parquet 폴더, PyIceberg 30분 처리 | 날짜 범위 원자 교체, 스냅샷으로 학습 재현 | 카탈로그로만 읽어야 함(경로 직접 읽기 금지) |
| 대만 표 형식 | Parquet | Iceberg | 한 번 만들고 끝나는 표 | — |
| 대시보드 경로 | Bronze → RDS 30분 (Silver 코드 import) | Silver를 기다림 | Silver는 하루 늦음 | 적재 파이프라인이 하나 더 생김 |
| 서빙 DB | **RDS PostgreSQL** (복사본) | Athena 직접 조회, DynamoDB | 집계 질의 ms 단위, 대화 기억까지 같은 DB(Redis 불필요) | 이중 저장 → `backfill`로 언제든 재생성 가능하게 |
| 합성 적재 | **Lambda + SQS DLQ** | Kafka·Spark 상시, MSK | 결정적 재생성이라 큐 불필요. 월 $10 vs $35~100+ | 스트리밍 경험은 로컬 판에만 |
| 추론 서빙 | **SageMaker 서버리스** (슬롯별) | 상시 엔드포인트, Lambda 안에서 모델 실행 | 30분에 한 번 짧게 → 쓴 만큼만. 3일 약 $0.13 | 콜드 스타트 약 22초(배치라 허용) |
| 판정 | **rules.json 규칙 파일** | 모델이 단계를 직접 결정 | 설명 가능, 모델 교체와 판정 기준 분리 | 규칙 변경도 리뷰를 거쳐야 함 |
| 학습 분할 | 시간순 | 무작위 70:15:15 | 미래 정보 누수 | 학습 데이터가 줄어듦 |
| 모델 | CatBoost 분류 | 로지스틱, XGBoost, LSTM, LightGBM | 같은 조건 비교에서 가장 좋음 | 회귀는 기준선 근처 → 참고값으로 강등 |
| 서버 | **EC2 ASG + ALB** | EKS·k3s, ECS Fargate, Lambda + API Gateway | 서비스는 컨테이너 2개(API·에이전트), 사용자는 팀·멘토 몇 명. EKS·k3s는 클러스터 운영이 서비스보다 큼. API Gateway는 약 30초에 요청을 끊지만 에이전트는 도구 여러 번 + LLM이라 더 길 수 있음(ALB 유휴 120초), Lambda는 RDS 연결 풀을 유지하지 못함. 상시 켜 두는 서버라 같은 사양이면 EC2(t3.small)가 Fargate보다 쌈 | OS·인스턴스 관리. 이미지는 ECR에 두어 Fargate로 옮길 길은 남김 |
| LLM 플랫폼 | **Bedrock** | 외부 LLM API 직접 호출 | 📌 (C 답 대기) API 키 대신 IAM, Guardrails·KB와 한 서비스 | 모델 선택지가 Bedrock 목록으로 제한 |
| 에이전트 모델 | Claude Haiku 4.5 | 더 큰 모델 | 도구 고르기엔 충분, 비용 | 📌 그래도 38일 비용의 46% |
| 에이전트 구조 | 직접 설계한 Supervisor | LangGraph 기본 Supervisor+ReAct | 같은 정답, 비용 1/4·시간 1/3 | 직접 유지보수 |
| 벡터 저장소 | OpenSearch (로그 도메인 공유) | RDS pgvector, OpenSearch Serverless | 📌 (C 답 대기) 로그용 도메인 재사용, KB 기본 지원 | 로그와 같은 단일 노드 |
| 가드레일 | 정규식 1차 + Bedrock 2차 | 하나만 | 놓치는 것이 서로 다름 | 약 380ms 추가 |
| 운영 현황판 | **Quick** (팀용 추이만) | Grafana, OpenSearch Dashboards | SPICE로 RDS 부하 고정, 28일 넘는 추이, 계산은 원천에서 | 체험 뒤 사용자당 $40/월 |
| 라이브 영상 | **IVS 비공개 채널** + 로컬 작업자 | AWS에서 직접 수신 | 봇 차단을 우회하지 않음, 서명 토큰으로 회원만 | 로컬 PC가 켜져 있어야 함 |
| 비밀값 | SSM SecureString(사람 등록) | Terraform으로 값 주입 | 공개 저장소, 상태 파일 평문 방지 | 새 환경마다 사람 손이 한 번 필요 |
| IaC | **Terraform** (스택 16개) | CDK, CloudFormation | `plan`이 바뀌는 자원을 한 줄씩 보여 줘 사람이 읽고 `apply`하는 규칙(AI는 plan까지만)에 맞음. 업무 단위 스택 16개로 나눠 5명이 서로의 자원을 건드리지 않고 따로 apply | 상태 파일 버킷·잠금을 직접 관리(`bootstrap` 스택) |

---

## 5. 장애와 트러블슈팅

### 원천이 3일 동안 빈 응답을 줬다 — 에러 알람으로는 못 잡는 장애

| 시각 (KST) | 응답 |
|---|---|
| 11-27 20:10 | **HTTP 200인데 측정 행 0건** (103바이트) |
| ~ 11-30 10:40 | 같은 빈 응답 → 해시가 안 바뀌어 원문 저장 없음, 실행 시각만 계속 기록 |
| 11-30 10:40 | 복구 |

- 우리 수집기는 한 번도 실패하지 않았습니다(오류 0, HTTP 200). 그래서 **Lambda 오류 알람은 조용했습니다.**
- 잡은 장치: 원문 점검이 `item_count = 0`을 메타에 남겼고, 상태 파일에서 `last_checked_at`은 계속 갱신되는데 `last_changed_at`만 멈춰 "수집 중단"이 아니라 "원천 갱신 없음"임을 구분했고, 매일 누락률 리포트가 빈 슬롯을 메일로 알렸습니다.
- **누락률을 우리 책임과 원천 장애로 나눠 셉니다** → 전체 7.51% 중 우리 책임 0.53%.
- **매일 Silver 파이프라인은 빈 표로 덮어쓰는 대신 멈췄습니다.** "결과가 0행이면 쓰기 전에 실패"라는 가드가 의도대로 동작했습니다.
- 그 3일은 다시 받을 수 없습니다. 학습은 그 구간을 보간·연결하지 않고, 화면은 `null` + 상태로 보여 줍니다.

### 원본이 틀렸다 — 크기와 줄 수로는 안 보이는 중복

- 대만 원본(v1)과 다시 받은 원본은 파일 크기와 줄 수(약 1억 5,972만 줄)가 거의 같았습니다.
- 줄 단위로 비교하니 **343만 줄(달마다 1.3~2.7%)이 v1에선 이미 받은 줄의 중복**이었고, 재수집본에선 실제 측정값이었습니다.
- 원본을 덮어쓰지 않고 `bronze2/` → `silver2/`를 나란히 만들어 비교했습니다. 옛 정상 값은 하나도 안 바뀌었고, 학습 가능 행은 **+43.6%** 늘었습니다.
- 정상 칸은 4.5%만 늘었는데 학습 행이 44% 늘어난 이유: 피처 6칸 + 정답 2칸이 다 있어야 하므로, 흩어진 빈 칸 하나가 앞뒤 최대 8행의 학습 자격을 없앴기 때문입니다.

<details>
<summary><b>그 밖의 트러블슈팅</b></summary>

| 증상 | 원인 | 해결 |
|---|---|---|
| 계약 검사 위반 3건 | 새 열·새 물질 행이 들어옴 | 계약 갱신 후 재반영 — 검사가 약속 변경을 잡아낸 사례 |
| 대시보드가 전날만 보임 | Silver가 하루 단위 | Bronze 직접 30분 경로 |
| 에이전트 조회 116초 | 굴뚝 범위 조인 | CTE + LATERAL, statement_timeout 20초 |
| RDS 메모리 부족 | micro에서 남은 메모리 58~127MB, 스왑 526MB | small로 상향 |
| SageMaker 16GB 메모리 부족 | 대만 전체 + RF 깊이 제한 없음 | RF 깊이 20·병렬 2 |
| CatBoost 번들에 트리 1개 | 조기 종료 설정 | 300개 학습 후 Validation AP 최대 지점 선택 |
| 합성 해시가 OS마다 다름 | gzip 헤더 OS 바이트 | `0xff` 고정 |
| 89.9996% 경계 판정 엇갈림 | 문자열 vs 숫자 반올림 | 문자열 기준 통일 |
| Lambda TLS 접속 실패 | 인증 라이브러리 버전 | 버전 고정 |
| Lambda 예약 동시성 설정 불가 | 계정 동시 실행 한도 10 | 한도 상향 뒤 1 |
| 정상 법령 질문 차단 | 가드레일 주제 정책 | 차단 목록 조정 |
| 연기 평가 점수 0.264 vs 0.453 | 직접 쓴 매칭 순서 버그 | 점수순 매칭 |
</details>

---

## 6. 데이터 엔지니어링 원칙

이 프로젝트에서 실제로 지킨 규칙들입니다. 팀 규칙 파일(`AGENTS.md`)과 원칙 문서에 적혀 있고, 사람과 AI 코딩 에이전트가 같은 파일을 읽습니다.

1. **원본은 불변.** 고치지 않고 지우지 않고 덮어쓰지 않습니다. 틀렸으면 새 경로에 나란히 만듭니다.
2. **완성 여부를 표지로.** 쓰는 쪽은 `_SUCCESS`를 마지막에, 읽는 쪽은 표지가 있는 것만.
3. **멱등.** 같은 실행을 두 번 돌려도 결과가 같습니다(키 기준 UPSERT, 범위 원자 교체).
4. **"없음"과 "0"을 구분.** 결측은 `null` + 상태 번호. 추론 실패도 `null`이지 "정상"이 아닙니다.
5. **성공한 잡도 의심한다.** 계약 검사, 0행 가드, pandas ↔ Spark 대조.
6. **원천 탓과 우리 탓을 나눠 센다.** 누락률을 책임 누락과 원천 장애로 분리.
7. **정본과 복사본을 나눈다.** S3가 정본, RDS는 언제든 다시 만드는 복사본.
8. **학습과 운영이 같은 코드를 쓴다.** 피처 함수 하나를 학습·추론·대시보드 적재가 import.
9. **비밀값은 코드 밖에.** 공개 저장소입니다. 키는 사람이 등록하고 코드는 이름만 압니다.
10. **AI 에이전트는 계획까지, 실행은 사람이.** `terraform apply`·`git push`는 설정 파일의 거부 목록으로 강제합니다.

---

## 7. 기술 스택

**AWS (30여 개 서비스, Terraform 스택 16개)**

| 분야 | 서비스 |
|---|---|
| 저장 | S3 (원본·EDA·추론·문서·로그·현황판·연기·상태 파일) |
| 수집·예약 | Lambda (20여 개), EventBridge Scheduler, SQS (DLQ) |
| 처리 | Glue (Spark 5.0·6.0, Data Catalog, 크롤러), Apache Iceberg, Athena, Step Functions |
| ML | SageMaker (학습 잡, 서버리스 추론 엔드포인트) |
| AI | Bedrock (Claude Haiku 4.5, Claude Sonnet 4.6, Titan Embeddings V2), Knowledge Bases, Guardrails |
| 검색·로그 | OpenSearch Service 2.19, Data Firehose, CloudWatch (로그·알람·구독 필터) |
| 서빙 | RDS PostgreSQL 16, EC2 Auto Scaling, ALB, ECR, CloudFront, Route 53, ACM, Cognito, IVS |
| 운영 | Amazon Quick (SPICE), SNS, Budgets, Cost Explorer |
| 네트워크·보안 | VPC (NAT·보안그룹·엔드포인트), IAM (최소 권한·GitHub OIDC), SSM Parameter Store, Secrets Manager, KMS |

📌 AWS Architecture Icons 한 줄

**언어·데이터·ML**

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![SQL](https://img.shields.io/badge/SQL-4479A1?logo=postgresql&logoColor=white)
![Apache Spark](https://img.shields.io/badge/Apache%20Spark-E25A1C?logo=apachespark&logoColor=white)
![Apache Iceberg](https://img.shields.io/badge/Apache%20Iceberg-4E8EE9)
![Apache Kafka](https://img.shields.io/badge/Apache%20Kafka-231F20?logo=apachekafka&logoColor=white)
![Apache Airflow](https://img.shields.io/badge/Apache%20Airflow-017CEE?logo=apacheairflow&logoColor=white)
![pandas](https://img.shields.io/badge/pandas-150458?logo=pandas&logoColor=white)
![CatBoost](https://img.shields.io/badge/CatBoost-FFCC00)
![LightGBM](https://img.shields.io/badge/LightGBM-02569B)
![XGBoost](https://img.shields.io/badge/XGBoost-189FDD)
![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?logo=pytorch&logoColor=white)
![YOLO](https://img.shields.io/badge/YOLO11-111F68)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C)

**서버·화면·인프라**

![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![React](https://img.shields.io/badge/React-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-646CFF?logo=vite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

<details>
<summary>버전·세부</summary>

| 분야 | 기술 |
|---|---|
| 언어 | Python 3.11~3.13, TypeScript, SQL, HCL |
| 데이터 | PySpark 3.5.4 / 4.1.1, pandas 2.2, PyArrow, awswrangler, Parquet(zstd) |
| 로컬 스트리밍 | Kafka, Spark, MinIO, Docker Compose, Airflow |
| ML | CatBoost 1.2.10, LightGBM 4.6.0, XGBoost 3.4.1, scikit-learn, PyTorch(LSTM), SHAP |
| 비전·영상 | Ultralytics YOLO11, SAM 2, OpenCV, Label Studio, ffmpeg |
| 에이전트 | LangGraph(StateGraph), Bedrock Converse, psycopg 3 pool |
| API | FastAPI, Uvicorn, PyJWT |
| 화면 | React 18, Vite, zustand, framer-motion, react-oidc-context, 네이버 지도 |
| 시험 | pytest 1,922개, Vitest 894개, ruff |
| IaC·CI/CD | Terraform 1.15.8 (AWS provider 6.x, S3 backend + lockfile), GitHub Actions 12개 워크플로 + OIDC |
| 협업 | Spec Kit, Claude Code, Codex, GitHub, Notion, Slack |
</details>

---

## 8. 팀과 일하는 방식

| 역할 | GitHub | 맡은 일 | 한 줄 미션 |
|---|---|---|---|
| A 플랫폼·AWS·통합 | `SungChul23` | 수집·Silver 실행·서빙·추론·운영 인프라, 화면 | 모두가 같은 환경에서 끊김 없이 돌게 한다 |
| B 수집·Bronze | `olchangiagi` | 수집 설계, Kafka·합성 데이터, 연기 CCTV | 놓친 데이터는 다시 못 받는다 — 누락 1% 이하 |
| C 데이터 계약·Silver | `gjfeel4512` | 정제 규칙·계약·ML-ready 정의 | 모두가 같은 약속으로 데이터를 읽고 쓴다 |
| D 분석·화면·RAG | `jaeyan42` | 관제 화면·API·에이전트 | 결과를 보이게, 설명되게 한다 |
| E 판정·AI·MLOps | `doeun-1202` | 모델 실험·평가·판정 규칙 | 규칙과 모델을 같은 조건에서 정직하게 비교한다 |

- **명세 먼저(Spec Kit).** 새 기능·새 스택·데이터 계약 변경은 `spec → plan → tasks → 구현` 순서로, PR에 명세와 코드를 함께 올리고 리뷰어는 명세부터 읽었습니다. 명세 47개.
- **규칙 파일 하나.** 사람과 AI 코딩 에이전트(Claude Code·Codex)가 같은 `AGENTS.md`를 읽습니다. 위험한 명령(인프라 적용, push)은 설정으로 막고 계획만 보여 준 뒤 사람이 실행했습니다.
- **역할별 폴더와 리뷰어.** 폴더별 담당 리뷰(CODEOWNERS), `main` 보호(승인 1명).
- 규모: 커밋 585, PR 74, Python 약 63,000줄, Terraform 약 10,000줄, 테스트 2,800여 개.

---

## 9. 회고와 한계

**배운 것**

1. **놓친 데이터는 다시 못 받는다** → 가장 중요한 일은 가장 단순하고 튼튼한 경로에.
2. **원본은 덮어쓰지 않고 나란히** → 그래서 재수집 비교가 가능했다.
3. **단위와 기준이 같은지가 데이터 양보다 먼저** → EPA를 1주 만에 접은 이유.
4. **측정해 보고 안 쓴 것도 결과다** → 합성 데이터, 회귀의 단계 판정, CO 모델.
5. **모델은 고르기만, 판정·문장은 코드가** → 판정 규칙 파일과 에이전트, 같은 원칙이 두 곳에서 나왔다.
6. **채택 기준은 결과를 보기 전에 적는다.**
7. **화면에 안 보이는 곳이 더 중요하다** → 에러 0인데 데이터가 0인 장애는 알람이 아니라 설계가 잡았다.

**한계 (정직하게)**

- 모델 정밀도는 약 20%입니다. 다섯 번 경고하면 한 번 맞는 수준이고, 외부 기준이 없어 "운영 가능한 수준"인지는 하루 오경보 수·선행 시간 같은 운영 지표로만 말할 수 있습니다.
- 반복 사용한 Test 기간은 탐색 평가입니다. 독립 검증은 프로젝트 이후 쌓이는 데이터로 해야 합니다.
- 대만과 국내 측정 기준(산소 보정 등)의 동일성은 공식 근거로 확인하지 못했습니다.
- 연기 모델은 작은 연기(<0.5%)를 40% 놓치고, 처음 보는 카메라의 흰 수증기 오경보가 17%입니다.
- 38일 비용의 46%가 에이전트 LLM이었습니다. 📌 원인과 줄인 방법.
- 📌 각자 한 줄 회고 (A~E)

---

## 10. 화면

📌 관제 지도 (전국 48칸, 단계별 기호)
📌 굴뚝 상세 — 추세·물질 선택·AI 사전 경고
📌 AI 예측 화면
📌 에이전트 '모키' 대화 + 근거 법령 링크
📌 CCTV 라이브 탭
📌 Quick 운영 현황판 (역할별 KPI)
📌 OpenSearch 운영 대시보드

<details>
<summary><b>저장소 구조</b></summary>

```
infra/stacks/        Terraform 스택 16개 (업무 단위로 독립 적용)
infra/modules/       raw-archive, scheduled-collector
services/            수집 · 누락률 · EDA · Silver · RDS 적재 · 추론 · 로그 · 현황판 · RAG · 가드 · API · 에이전트
k_tms_synthetic*/    합성 생성기
smoke-video-analysis/  연기 영상 분석
specs/               역할별 명세 (a-platform · b-collection · c-contract · d-analytics · e-ml)
```
화면은 별도 저장소 `SungChul23/smokestack-guard-web-v3`
</details>
