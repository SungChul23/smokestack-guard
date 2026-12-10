# 결정 기록 · 트러블슈팅

피드백 결론 2번 "**선택에 대한 이유**"에 답하는 절. 형식: 고른 것 / 버린 것 / 이유 / 근거.

## 결정 (고른 것 vs 버린 것)

| 주제 | 고른 것 | 버린 것 | 이유 | 근거 |
|---|---|---|---|---|
| 수집 실행 | Lambda 10분 단독 | 팀 PC Docker + Airflow | 놓친 데이터는 다시 못 받음, PC는 꺼짐 | spec 001, 기획서 |
| 원본 보존 | 해시 바뀔 때만 gzip 원문 + `_SUCCESS` | 매번 저장 / 파싱 후 저장 | 저장비·원본 불변·완성 여부 판별 | spec 007 |
| 학습 데이터 | 대만 CEMS → 국내 실측 단독 | 미국 EPA | 단위(lbs/mmBtu vs ppm)·법적 기준 없음 | 11-04 결정 문서 |
| 원본 오류 | `bronze2/silver2` 나란히 | 덮어쓰기 | 원본 불변, 비교 가능 | spec 006 |
| 국내 Silver | Glue + Iceberg 매일 | PyIceberg 30분 체인 | 재계산·버전 고정, 30분은 화면·추론만 필요 | spec 008 |
| 대시보드 데이터 | Bronze → RDS 30분 직접 | Silver 대기 | Silver가 하루 늦음 | spec 012, 7차 멘토 |
| 합성 적재(AWS) | Lambda 직접 + SQS DLQ | Kafka·Spark 상시 | 운영비·복잡도 | 6차 멘토 |
| 분할 | 시간순 24/6/6개월 | 무작위 70:15:15 | 미래 누수 | 4차 멘토 |
| 지표 | F2·AP·사건 탐지·하루 오경보 | 정확도·F1 | 양성 1% 미만, 놓치면 더 비쌈 | E #20 |
| 모델 | CatBoost 분류 | 로지스틱·XGB·LSTM·LightGBM | 같은 조건 비교 결과 | E #103·#122 |
| 판정 | rules.json 규칙 파일 | 모델이 직접 단계 결정 | 설명 가능, 모델 교체와 분리 | spec 019, PR #123 |
| 추론 서빙 | SageMaker 서버리스 슬롯별 | 상시 엔드포인트 | 30분에 한 번 → 비용 | spec 019 |
| 에이전트 | 직접 짠 Supervisor(LangGraph StateGraph만) | LangGraph 기본 Supervisor+ReAct | 같은 정답, 비용 1/4·시간 1/3 | PR #112 |
| 에이전트 문장 | 코드가 만든다 | 모델이 쓴다 | 숫자·이름 환각 차단 | PR #114 |
| 모델 크기 | Haiku 4.5 | 큰 모델 | 토큰 = 돈, 도구 고르기엔 충분 | 7차 멘토 |
| 가드레일 | 정규식 1차 + Bedrock 2차 | 하나만 | 각자 놓치는 게 다름 | spec 017 |
| RAG 전처리 | 로컬 md 변환·검사 후 업로드 | PDF 그대로 색인 | 표·조문 깨짐 검사, 원본 PDF 비공개 | spec 016 |
| 운영 현황판 | Quick(팀용 추이만) | Quick 에이전트·보고서 | 이미 만든 것과 겹침 | spec 020 |
| 연기 라이브 | 로컬 작업자 + 결과 릴레이 + IVS | AWS에서 YouTube 수신 | 봇 확인 차단, 우회 안 함 | spec 105 |
| 비밀값 | SSM SecureString(사람 등록), Terraform은 이름만 | `aws_ssm_parameter`로 값 | 공개 저장소, 상태 파일 평문 | AGENTS.md |
| 화면 저장소 | 별도 저장소(v3) | 같은 저장소 | 화면 CI/CD 분리 | PR #95 |
| RDS 크기 | db.t4g.small (12-04) | micro | 남은 메모리 58~127MB, 스왑 526MB | `tms-database/variables.tf` |

## 트러블슈팅

| 증상 | 원인 | 해결 | 출처 |
|---|---|---|---|
| 대만 원본에 중복 3.4M줄 | 웹 미리보기로 받으며 행 변경 | 재수집, `bronze2/silver2` 비교 | spec 006 |
| C Silver PR 되돌림·재머지 반복 | 📌 C 확인 | | PR #17·21·22·24·25·26 |
| SageMaker 16GB 메모리 부족, RF 실행 4건 실패·중단 | 대만 데이터 전체 + RF 깊이 제한 없음, 최대 실행 시간 초과 | RF 깊이 20·병렬 작업 2로 V1.1 완료 | E 보고서 03·부록 B |
| CatBoost 모델에 트리가 1개만 저장 | 조기 종료 설정 | 300개 학습 후 Validation AP 최대인 299개 선택 (N5.1-C → N5.2-C) | E 보고서 08 |
| 회귀 평균 오차는 좋은데 위험 진입을 못 잡음 | 회귀는 평균을 맞추는 목적 | 경고는 분류만, 회귀는 참고값 | E 보고서 11 |
| CleanSYS가 3일간 HTTP 200 + 0건 | 원천 기관 장애 | 원문 점검·상태 파일·누락률 리포트로 감지, 책임 누락과 분리 집계 | [21](21-observability.md) |
| Windows에서 모델 로드 `input stream corrupted` | 플랫폼 차이 | Linux 컨테이너에서 xgboost 3.4.1 고정 | E 보고서 11-17 |
| 합성 해시가 OS마다 다름 | gzip 헤더 OS 바이트 | 0xff 고정 | B 노션 |
| 89.9996% 경계 판정 엇갈림 | 문자열 vs 숫자 반올림 | 문자열 기준 통일 | B 노션 |
| pg8000 TLS 접속 실패 | scramp 1.5 | scramp 1.4.6 고정 | `dashboard-load/pyproject.toml` |
| Lambda 예약 동시성 설정 불가 | 계정 한도 10 | 쓰지 않음, 한도 상향 후 1 | AGENTS.md |
| 116초 걸리는 에이전트 조회 | 굴뚝 범위 조인 | CTE + LATERAL, statement_timeout 20초 | PR #114 |
| 법령 질문을 가드레일이 막음 | 주제 정책 `internal_info` | 차단 목록 조정 | PR #109 |
| 대시보드가 전날만 보임 | Silver 하루 단위 | Bronze 직접 30분 경로 | spec 012 |
| Quick `INTERNAL_FAILURE` | 📌 원인 | | 포트폴리오 |
| S08 세그멘테이션 모두 실패 | 360p 라벨 → 작은 연기 "없음" 학습 | S07 유지, 해상도 맞추기 교훈 | B 노션 |
| 평가 점수 0.264 vs 0.453 | 직접 쓴 매칭 순서 버그 | 점수순 매칭 | B 노션 |
| AWS에서 YouTube 수신 막힘 | `LOGIN_REQUIRED` 봇 확인 | 로컬 작업자 결과 릴레이 | spec 105 |
| PowerShell git CRLF | 줄 끝 변환 | git은 WSL에서만 | A 개인 규칙 |
| 마이그레이션 번호 충돌(009~012) | A·D 같은 번호대 | D는 301~400 대역 | PR #109 |
