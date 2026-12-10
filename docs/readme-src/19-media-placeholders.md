# 그림·캡처·영상 자리 목록 📌

아키텍처는 바뀔 수 있어 **자리만** 둔다. 메인에는 통합 아키텍처 하나, 나머지는 그 이야기가 나오는 장에. 파일은 `docs/assets/` 아래(예정).

## 아키텍처

| # | 그림 | 들어갈 곳 | 담당 | 상태 |
|---|---|---|---|---|
| 1 | **통합 아키텍처** (수집 → Silver → 추론 → 서빙·에이전트 → 운영, 연기 라이브 곁가지) | §2/§3 | A | 📌 (공개 아티팩트 초안 있음) |
| 2 | 수집·Bronze (Scheduler → Lambda → S3 raw, SSM, 알람 → SNS) | 1장 | A | 📌 |
| 3 | Athena EDA (대만 JSONL → Glue → Parquet → 카탈로그 → Athena) | 0장 | A | 📌 |
| 4 | Silver 매일 (Step Functions: Glue Silver → ML-ready → 계약 검사 → SNS, DLQ) | 2장 | A·C | 📌 |
| 5 | 합성 (로컬 Kafka → Spark → MinIO / AWS Lambda → S3) 나란히 | 2.5장 | B | 📌 |
| 6 | 모델 실험 흐름 (V1 → V2 → V4 → CatBoost) | 3장 | E | 📌 |
| 7 | 추론 (Scheduler → Step Functions → Lambda 5 → SageMaker 서버리스 → S3 gold → RDS → SNS) | 4장 | A | 📌 |
| 8 | 서비스 (Route 53 → CloudFront → S3 / ALB → EC2 → RDS, Cognito, CI/CD OIDC) | 5장 | A | 📌 |
| 9 | 에이전트 흐름 (가드 → 가드레일 → Supervisor → 분야 Agent → 도구 → 코드 문장) | 6장 | D | 📌 |
| 10 | 지식 기반 (PDF → md → S3 → Bedrock KB → OpenSearch) | 6장 | A | 📌 |
| 11 | 연기 라이브 (YouTube → 로컬 작업자 → IVS / S3 → API → 화면) | 7장 | B·A | 📌 |
| 12 | 운영 현황판 (각 원천 → 요약 Lambda → S3 → Athena / RDS → Quick) + 로그(CloudWatch → Firehose → OpenSearch) | 8장 | A | 📌 |

## 화면 캡처 (맨 아래 절)

| # | 화면 | 담당 |
|---|---|---|
| 1 | 관제 화면 (전국 지도·48칸, 다크) | A/D |
| 2 | 굴뚝 상세 (물질 7종) | A |
| 3 | AI 사전 예측 | A |
| 4 | 에이전트 모키 대화 (데이터·판정·법령 각 1) | D |
| 5 | PDF 리포트 | D |
| 6 | CCTV 탭 (박스·경보 로그·면적 그래프) | B/A |
| 7 | Quick 현황판 탭 5개 | A |
| 8 | OpenSearch Dashboards (로그·가드 기록) | A |

## 영상

| # | 영상 | 담당 |
|---|---|---|
| 1 | 시연 전체 (필요성 → 파이프라인 → 대시보드 → 에이전트 → CCTV) | 팀 |
| 2 | 연기 경보 GIF | B |
| 3 | 에이전트 질문 GIF | D |
