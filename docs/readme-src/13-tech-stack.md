# 기술 스택 (전부)

출처: `infra/**/*.tf` 리소스 타입 집계, `pyproject.toml`·`requirements*.txt`, web-v3 `package.json`, `.github/workflows`, Dockerfile, spec plan의 Technical Context. 기준일 2026-12-10.

## AWS — 30여 개 서비스

Terraform 리소스 수(괄호)는 `grep '^resource "aws_…'` 집계. 스택 16개.

| 분야 | 서비스 | 어디에 쓰나 | 스택 |
|---|---|---|---|
| 저장 | **Amazon S3** (60) | 원본(raw)·EDA·추론 결과·문서·로그·현황판·연기 기록·Terraform 상태 | 거의 전부 |
| 수집·예약 | **AWS Lambda** (16 정의, 함수 20개+) | 수집·누락률·합성 적재·계약 검사·RDS 적재·추론 5단계·로그 라우터·요약 수집 | collection·synthetic·silver·dashboard-load·inference·log-search·ops |
| | **Amazon EventBridge Scheduler** (8) | 10분 수집, 30분 적재·추론, 매일 리포트·Silver·요약 | |
| | **Amazon SQS** | 합성 적재 실패 보관함(DLQ) | synthetic |
| 처리 | **AWS Glue** (17) | Spark Job(Glue 5.0·6.0), 크롤러, Data Catalog | eda·silver·ops |
| | **Apache Iceberg** (Glue 카탈로그) | K-TMS Silver·ML-ready 매일 갱신 | silver |
| | **Amazon Athena** (3) | EDA 워크그룹, 현황판 데이터 소스 | eda·ops |
| | **AWS Step Functions** (3) | Silver 매일, 대시보드 적재, 추론 30분 | silver·dashboard-load·inference |
| ML | **Amazon SageMaker** (3) | 학습 Job(E), **서버리스 추론 엔드포인트**(슬롯별) | inference |
| AI | **Amazon Bedrock** — Claude Haiku 4.5 (에이전트), Claude Sonnet 4.6 (PDF→md 변환·비교), Titan Embeddings V2 | 에이전트·RAG | agent·rag |
| | **Bedrock Knowledge Bases** (2) | 법령·업무편람 RAG | rag |
| | **Bedrock Guardrails** (2) | 에이전트 2차 검사 | agent-guard |
| 검색·로그 | **Amazon OpenSearch Service** (3) — 2.19, t3.small.search | 로그 `tms-logs`, 벡터 `rag-docs`, Dashboards | log-search·rag |
| | **Amazon Data Firehose** | 로그 전달 3개 | log-search |
| | **Amazon CloudWatch** (18) | 로그 그룹(14일), 알람, 구독 필터 | 전부 |
| 서빙 | **Amazon RDS for PostgreSQL** 16 (db.t4g.small, pgvector 지원) | obs·ref·ml·app — 서비스용 복사본 | database |
| | **Amazon EC2** + Auto Scaling + Launch Template (t3.small ×2 역할) | dashboard-api·agent 서버, 배스천 | app·database |
| | **Elastic Load Balancing (ALB)** (5) | 서버 앞단 | app |
| | **Amazon ECR** (4) | 서버 이미지 | app |
| | **Amazon CloudFront** (4) + OAC | 화면·API 앞단 | serving |
| | **Amazon Route 53** (8) | 도메인 | foundation |
| | **AWS Certificate Manager** (5) | 인증서 | serving |
| | **Amazon Cognito** (7) | Google 로그인 + 초대 코드 | serving |
| | **Amazon IVS** (2) | 연기 라이브 비공개 채널 3개 | smoke-live |
| | **Amazon QuickSight (Quick)** (7) | 팀 운영 현황판(SPICE) | ops-dashboard |
| 네트워크 | **Amazon VPC** (24) — 서브넷, NAT Gateway, Internet Gateway, EIP, 보안그룹, VPC 엔드포인트 | | network |
| 보안·설정 | **AWS IAM** (183) — 역할·정책, GitHub OIDC | 최소 권한 | 전부 |
| | **AWS Systems Manager Parameter Store** (15) | API 키(SecureString, 사람이 등록), 설정값, 배포 이미지 태그 | |
| | **AWS Secrets Manager** (2) | 현황판 읽기 전용 DB 비밀(값은 사람이) | ops-dashboard |
| | **AWS KMS** | 암호화 | |
| 알림·비용 | **Amazon SNS** (11) | 알람·단계 변경·스냅샷 알림 메일 | |
| | **AWS Budgets** (3), **Cost Explorer**(요약 수집 Lambda가 읽음) | 비용 알림·현황판 비용 | foundation·smoke-live·ops |

## 언어·데이터·ML

| 분야 | 기술 | 버전·비고 |
|---|---|---|
| 언어 | **Python** 3.11 / 3.12(Lambda·연기) / 3.13(EDA), **TypeScript**, **SQL**, **HCL** | Python 약 63,000줄, Terraform 약 10,000줄 |
| 데이터 | **Apache Spark (PySpark)** 3.5.4 / 4.1.1, **pandas** 2.2, **NumPy**, **PyArrow**, **awswrangler**, Parquet | |
| 스트리밍(로컬) | **Apache Kafka** (confluent-kafka, Kafka UI), Spark, **MinIO**, **Docker Compose** | B 합성 파이프라인 |
| 오케스트레이션(로컬) | **Apache Airflow** | B 101 수집 DAG |
| ML | **XGBoost** 3.4.1, **LightGBM** 4.6.0, **CatBoost** 1.2.10, **scikit-learn**(RF), **PyTorch**(LSTM), SHAP(`pred_contribs`), Chronos-2·TimesFM 2.5(시험) | |
| 비전 | **Ultralytics YOLO11** (yolo11n / -seg), **SAM 2**, **OpenCV**, Pillow, Label Studio, D-Fire·IJmond 데이터셋 | |
| 영상 | **ffmpeg**(RTMPS), streamlink / yt-dlp | 연기 작업자 |
| 에이전트 | **LangGraph** (StateGraph·Send만), Bedrock Converse, psycopg pool | LangChain 모델 래퍼는 안 씀 |
| RAG 전처리 | pypdf, PyMuPDF, PyYAML | |

## 서버·화면

| 분야 | 기술 |
|---|---|
| API | **FastAPI**, Uvicorn, PyJWT(Cognito·IVS ES384 서명), psycopg 3(pool), pg8000(Lambda) |
| 화면 v3 | **React** 18, TypeScript, **Vite**, zustand, framer-motion, react-oidc-context / oidc-client-ts, react-markdown + remark-gfm, 네이버 지도 API |
| 시험 | **pytest**(테스트 함수 1,922개 / 에이전트 실행 1,913건), **Vitest** + Testing Library + jsdom(v3 894개), ruff |
| 컨테이너 | **Docker** (API·에이전트·추론 서빙 이미지, Spark·Kafka 로컬) |

## 인프라·협업

| 분야 | 기술 |
|---|---|
| IaC | **Terraform** 1.15.8, AWS provider ~> 6.0, S3 backend(use_lockfile), 스택 16개 + 모듈 2개 |
| CI/CD | **GitHub Actions** 12개 워크플로(서비스별 시험·배포), OIDC로 AWS 인증(`configure-aws-credentials`, `amazon-ecr-login`) |
| 명세 | **Spec Kit** v1.2.5 (spec → plan → tasks → implement), `AGENTS.md` 팀 공통 규칙 |
| AI 코딩 | **Claude Code**, **Codex** (같은 AGENTS.md를 읽음) |
| 협업 | GitHub(Issues·PR·CODEOWNERS), Notion, Slack, Google Drive |
| 화면 시안 | Google AI Studio (v3 화면 프롬프트) |

## 아이콘 계획 📌

- **AWS**: 공식 [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/) 패키지에서 위 32개 서비스 SVG를 골라 `docs/assets/stack/aws/`에 둔다 (아키텍처 그림에도 같은 아이콘). Simple Icons에는 AWS 아이콘이 대부분 없다.
- **기술**: shields.io 배지(`https://img.shields.io/badge/-Python-3776AB?logo=python&logoColor=white`) 또는 skillicons.dev 한 줄. 후보:
  `python, typescript, react, vite, fastapi, postgres, docker, terraform, githubactions, apachespark, apachekafka, apacheairflow, pandas, numpy, scikitlearn, pytorch, opencv, langgraph(배지 없음 → 텍스트), anthropic(Claude), elasticsearch/opensearch, minio, notion, slack`
- 배지 한 줄짜리 초안:

```md
![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![React](https://img.shields.io/badge/React-61DAFB?logo=react&logoColor=black)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Apache Spark](https://img.shields.io/badge/Apache%20Spark-E25A1C?logo=apachespark&logoColor=white)
![Apache Kafka](https://img.shields.io/badge/Apache%20Kafka-231F20?logo=apachekafka&logoColor=white)
![Apache Iceberg](https://img.shields.io/badge/Apache%20Iceberg-4E8EE9)
![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)
```
