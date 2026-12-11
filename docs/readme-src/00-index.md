# README 소스 모음 (메인 README 재료)

메인 `README.md`를 다시 쓰기 위한 **원재료 창고**다. 메인에 바로 넣지 않고, 이야기·숫자·결정·기술 스택을 출처와 함께 여기에 모은다. (이슈 #140)

- 수집일: 2026-12-10 (git 전체 브랜치·이슈 64개·PR 74개·spec 47개·노션 회의록·피드백·B 실험 페이지·E 실험 종합 보고서·S3 용량 실측)
- 원칙: **숫자마다 출처와 기준일**을 붙인다. 날마다 바뀌는 숫자(굴뚝 수 등)는 기준일 필수, 가능하면 누적 숫자를 쓴다.
- 공개 저장소다. 팀원 실명·실제 사업장명·비밀값·노션 내부 링크는 넣지 않는다. 사람은 역할(A~E)과 GitHub 아이디로 쓴다.
- 📌 표시 = 메인에 넣을 때 사람이 채우거나 확인할 자리.

## 파일

| 파일 | 내용 | 메인 README의 어디에 |
|---|---|---|
| [01-timeline.md](01-timeline.md) | 날짜별 연대기 (회의·이슈·PR·전환점) | 여정 전체의 뼈대, 부록 연표 |
| [02-why-and-plan-vs-reality.md](02-why-and-plan-vs-reality.md) | 왜 만들었나, 기획(10-28) vs 실제 | §1 문제, §2 한눈에 |
| [03-chapter0-domain.md](03-chapter0-domain.md) | 0장: EPA 좌절 → 대만 CEMS, 1주 EDA, Athena 분석 환경 | 0장 |
| [04-collection-bronze.md](04-collection-bronze.md) | 1장: 수집·Bronze·확정 표지·누락률 (A·B) | 1장 |
| [05-silver-contract.md](05-silver-contract.md) | 2장: Silver·ML-ready·Iceberg·계약 (C·A) | 2장 |
| [06-synthetic.md](06-synthetic.md) | 2.5장: 학습용 합성 데이터 v1→v2, Kafka (B·A) | 2장 곁가지 |
| [07-ml.md](07-ml.md) | 3장: 모델 실험 연대기 N1→N5.2 (E) | 3장 |
| [08-inference.md](08-inference.md) | 4장: 추론 파이프라인·판정 규칙 v2 (A·E) | 4장 |
| [09-serving-dashboard.md](09-serving-dashboard.md) | 5장: 서비스 인프라·RDS 적재·화면·예측 API (A·D) | 5장 |
| [10-agent-rag-guard.md](10-agent-rag-guard.md) | 6장: 에이전트 모키·RAG·가드레일 (D·A) | 6장 |
| [11-smoke-live.md](11-smoke-live.md) | 7장: 연기 CCTV — YOLO + IVS 라이브 (B·A) | 7장 |
| [12-ops-kpi.md](12-ops-kpi.md) | 8장: 운영 — 역할별 KPI 현황판(Quick)·로그(OpenSearch)·비용 | 8장 |
| [13-tech-stack.md](13-tech-stack.md) | 기술 스택 전체 + 아이콘 계획 | 기술 스택 절 |
| [14-numbers.md](14-numbers.md) | 숫자 모음 (출처·기준일·사람이 잴 것) | 곳곳 + 숫자 절 |
| [15-decisions-troubleshooting.md](15-decisions-troubleshooting.md) | 결정 기록(고른 것 vs 버린 것)·트러블슈팅 | 결정·회고 절 |
| [16-feedback-lessons.md](16-feedback-lessons.md) | 멘토·매니저 피드백과 반영, 교훈 | 회고 절 |
| [17-team-process.md](17-team-process.md) | 팀·역할·Spec Kit·AGENTS.md·커밋 통계 | 팀 절 |
| [18-spec-index.md](18-spec-index.md) | spec 47개 색인 | 부록 |
| [19-media-placeholders.md](19-media-placeholders.md) | 아키텍처·스크린샷·영상 자리 목록 | 그림 자리 |
| [20-e-ml-report.md](20-e-ml-report.md) | E 실험 종합 보고서(V1~V7, 72개 모델) 절 번호대로 정리 | 3장 근거·부록 |
| [21-observability.md](21-observability.md) | 보이지 않는 곳: 장애 감지·알림·관측 (CleanSYS 3일 장애 사례) | 1장·8장 사이 또는 따로 한 장 |
| [23-why-template.md](23-why-template.md) | "왜 이걸 골랐나" 답 템플릿 (A가 채움) | 결정 표 재료 |
| [24-pipeline-metrics.md](24-pipeline-metrics.md) | DE 지표: 수집·누락률·Silver·상태 머신·신선도·비용·에이전트·라이브 | 숫자 카드, 장마다 |
| [25-yolo.md](25-yolo.md) | 연기 CCTV 모델 설명 (YOLO11n, 데이터, 결정·실패, 시간 처리) | 7장 |
| [22-medallion.md](22-medallion.md) | 메달리온(Bronze·Silver·Gold) — 층마다 규칙, Bronze를 원본 그대로 둔 이유, 층을 건너뛴 곳 | §2/§3 아키텍처 바로 다음 |

## 메인 README 뼈대(합의된 것)

1. 측정값 하나의 여정 — 굴뚝 30분 값 하나가 수집 → Silver → 모델 → 판정 → 화면·에이전트까지 가는 길로 장을 나눈다.
2. 통합 아키텍처는 §2/§3에 하나만. 나머지 그림(파이프라인·지식 기반 등)은 그 이야기가 나오는 장에 둔다. 지금은 📌 자리만.
3. 영어 요약 없음.
4. 화면 캡처·영상은 맨 아래 절, 자리만.
5. 기술 스택은 빠짐없이, AWS 아이콘 + 기술 아이콘.
6. 운영(Quick 역할별 KPI) 장을 따로 둔다 — 운영 중 나온 데이터로 만든 파이프라인이기도 하다.
