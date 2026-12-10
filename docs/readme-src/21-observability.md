# 보이지 않는 곳을 보이게 — 장애 감지·알림·관측

> 데이터 엔지니어링 프로젝트라, 화면에 안 보이는 부분(파이프라인이 제대로 돌고 있는지, 원천이 멀쩡한지)에 더 신경을 썼다.

## 대표 사례: CleanSYS가 3일간 빈 응답을 줬다 (11-27 ~ 11-30)

자세한 시각표는 [04](04-collection-bronze.md#사건-cleansys가-데이터를-안-줬다-11-27--11-30).

- 11-27 20:10 KST부터 공개 API가 **HTTP 200 + 측정값 0건**을 돌려줌. 11-30 10:40 복구.
- 우리 수집기는 오류 0 — "실패"가 아니라 "원천이 비어 있음"이라 **Lambda 오류 알람으로는 못 잡는 장애**.
- 잡은 장치:
  1. 원문 점검 — 저장 전에 `result_code`, `total_count`, `item_count`를 확인해 메타에 남김
  2. 상태 파일 — `last_checked_at`(매 실행 갱신) vs `last_changed_at`(원천이 바뀐 시각)으로 "수집 중단"과 "원천 갱신 없음"을 구분
  3. 매일 누락률 리포트 — 빈 슬롯을 세서 SNS 메일, 기관 장애 슬롯은 따로 집계 (책임 0.69% vs 전체 9.51%)
- 후속: E는 그 구간을 보간·연결하지 않음(#101), 화면은 null + 상태로 표시. 그 3일은 다시 받을 수 없다.

## 알림·감지 장치 전체

| 대상 | 감지 | 알림·기록 | 출처 |
|---|---|---|---|
| 수집 Lambda | `Errors` 알람 | SNS 메일 | 모듈 `scheduled-collector` |
| 누락률 리포트 Lambda | `Errors` 알람 | SNS 메일 | 같은 모듈 |
| 수집 원천 | 원문 점검·해시·상태 파일 | 메타·`latest.json` | spec 001·007 |
| 슬롯 누락 | 전날 30분 슬롯 누락 수 | **SNS 메일 `[TMS] <날짜> 슬롯 누락 N개`** | spec 002 |
| 원본 완성 여부 | `manifest.json` → `_SUCCESS` 마지막 | 읽는 쪽은 표지 있는 폴더만 | spec 007 |
| Silver·ML-ready 매일 | Step Functions 실패, 계약 검사 Lambda | SNS, 실행 기록 `_runs/` | spec 008·010 |
| 합성 적재 | 실패 메시지 → SQS DLQ, **DLQ 비어 있지 않음 알람** | SNS | spec 011 |
| 학습 스냅샷 | 매일 05:00 새 스냅샷 | SNS 메일 (E가 고정할 스냅샷 ID) | spec 015 |
| 대시보드 적재 | 상태 머신 실패 → `[tms] dashboard load failed` | SNS | spec 012 |
| 추론 | 실패 → `[tms] inference failed`, **ExecutionsTimedOut 알람**, 새 관측 없으면 생략 | SNS | spec 019 |
| 판정 단계 변경 | 단계 변경 | SNS `stage` 토픽 | spec 019 |
| 모든 상태 머신 | EventBridge 규칙 SUCCEEDED·FAILED·TIMED_OUT·ABORTED | OpenSearch 로그 | spec 014 |
| 서비스 로그 | CloudWatch → 라우터 → Firehose → OpenSearch, 전달 실패분은 S3 | Dashboards | spec 014 |
| 에이전트·가드레일 | 활동 로그(`status`, `event=agent_signal`), 가드 기록 | Dashboards, 현황판 D 탭 | spec 017·020 |
| 비용 | AWS Budgets, IVS 예산, Cost Explorer 요약 | 메일, 현황판 | foundation·022·020 |
| 연기 작업자 | 살아 있음 신호(heartbeat) | 사이트 "분석 일시 중지" 표시 | spec 105 |

## 보는 화면

| 화면 | 누가 | 무엇 |
|---|---|---|
| **Quick 운영 현황판** (5개 탭) | 팀·멘토 | 역할별 미션 KPI의 **추이** — 누락률, Silver·계약, 모델 채점, 추론·판정 분포, 에이전트 → [12](12-ops-kpi.md) |
| **OpenSearch Dashboards** | A | 오류 수, API 요청 수·평균 응답·응답 시간 추이, 서비스별 오류·로그 양, **상태 머신 실행 결과**, **수집 원본 변경 회차**, 가드 기록 |
| SNS 메일 | 담당 | 실패·누락·스냅샷·단계 변경 |

## 원칙

- **실패를 숨기지 않는다**: 저장 실패해도 답은 나가되(에이전트), 실패는 기록·알림으로 남긴다.
- **"없음"과 "0"을 구분한다**: 측정값 없는 칸은 null + 상태 번호. 추론 실패는 null이지 "정상"이 아니다.
- **원천 탓과 우리 탓을 나눈다**: 누락률을 책임 누락과 기관 장애로 나눠 센다.
- **알림은 사람이 행동할 수 있는 것만**: 📌 실제 메일 수·오탐 알림 정리 (사람이 확인)

## 📌 그림·캡처
- 알림 흐름 한 장 (각 파이프라인 → CloudWatch 알람/상태 머신 실패 → SNS → 메일, 로그 → OpenSearch, 요약 → Quick)
- 누락 알림 메일 캡처, OpenSearch 운영 현황 캡처
