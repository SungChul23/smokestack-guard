# Quickstart: 팀 운영 현황판 (020) 검증

이 기능이 동작함을 확인하는 순서다. 구현 코드는 tasks에서 만든다. 적용(apply·migrate·비밀 값 넣기·콘솔)은 **사람**이 한다.

## 0. 준비

- 019(#99) 마이그레이션 009·010이 DB에 적용돼 있다(`ml.*`). 011은 009·010 뒤 번호라 **#99가 main에 먼저 머지**돼야 한다.
- Quick 계정: Enterprise, 관리자(지금은 루트). 체험 종료일을 research R2에 적는다.
- PowerShell `$env:TF_VAR_alert_email`은 이 스택에 필요 없다(알림 없음).

## 1. 적용 순서

| # | 무엇 | 누가 | 확인 |
|---|---|---|---|
| 1 | `tms-network` plan·apply: 보안 그룹 `tms-quick` + 규칙 3개 | 사람 | 다른 규칙이 바뀌지 않는다 |
| 2 | `migrate`: `011_ops_views.sql` (계정 `tms_ops_reader`, 뷰 5개) | 사람 (`run_dashboard_load.py migrate --dry-run` 먼저) | 011만 나온다 |
| 3 | `tms-ops-dashboard` plan·apply (`data_source_enabled=false`): VPC 연결 역할, VPC 연결, 비밀 껍데기 | 사람 | VPC 연결 상태 `AVAILABLE` |
| 4 | 비밀번호 넣기: 배스천 터널을 열고 `python run_dashboard_load.py ops-reader-password` (비밀번호를 만들어 DB `ALTER ROLE`과 비밀 `put-secret-value`에 같이 넣음, 값은 출력하지 않음) | 사람 | "완료 … 버전 …"만 나온다 |
| 5 | Quick 콘솔: 관리 → Security & permissions → AWS Secrets Manager → 위 비밀 선택 | 사람 | `aws-quicksight-secretsmanager-role-v0` 역할이 생긴다 |
| 6 | `tms-ops-dashboard` apply (`data_source_enabled=true`): RDS·Athena 데이터 소스, 데이터셋 9개, 갱신 예약, 수집 Lambda·현황판 버킷·Glue·Athena | 사람 | 데이터 소스 상태 `CREATION_SUCCESSFUL`, 첫 전체 가져오기 성공 |
| 6-1 | 수집 Lambda 지난 기록 채우기: `aws lambda invoke --function-name tms-ops-collect --payload '{"from":"2026-11-19","to":"<어제>"}'` (서버 로그 요약은 14일 안만) → Quick Athena 데이터셋 4개 첫 가져오기 | 사람 | `ops/<테이블>/dt=…/part.jsonl`이 날짜마다 생긴다 |
| 7 | 콘솔에서 분석 → 대시보드 "팀 운영 현황판" (탭: 모델, 플랫폼·비용, 수집, 데이터 계약, 에이전트) | 사람(작성자) | §3 |
| 8 | 자산 묶음 내보내기 → `services/ops-dashboard/bundle/` 저장 → 비밀값 없는지 확인 → 커밋 | 사람 | §5 |

## 2. 기준선 SQL (DB에서 직접, 관리자 계정)

현황판 숫자와 대조할 값이다. 12-01 손 채점(019 research R16·R17)과 같아야 한다.

```sql
-- ① 모델 채점: 기대 15:30 nox_clf N4.1-C tp 5 · tn 1579 · fn 6 · fp 21 · unscored 69 / 12:30 sox_clf S3-C tp 0 · fp 3
SELECT measured_at, slot, model_id, n_pred, tp, tn, fn, fp, unscored
FROM ml.v_ops_model_score
WHERE measured_at IN ('2026-12-01 12:30', '2026-12-01 15:30') AND slot LIKE '%clf'
ORDER BY 1, 2;

-- ② 커버리지: 기대 15:30 nox 모델이 봄 11(n_caught 5) · 상태 이상 10 · 이력 부족 2
SELECT reason, n_entered, n_caught FROM ml.v_ops_coverage
WHERE measured_at = '2026-12-01 15:30' AND item = 'nox' ORDER BY 1;

-- ③ 판정 분포: 기대 15:30 합계 판단 보류 1480 · 정상 2443 · 주의 94 · 경고 51 · 위험 11 · 초과 2
SELECT stage, sum(n) FROM ml.v_ops_stage WHERE measured_at = '2026-12-01 15:30' GROUP BY 1;

-- ④ 진입 예측 정의 대조: 응답 entry_pred_60m vs 반올림 임계값 손 채점 — 0행이어야 한다
SELECT p.slot, count(*) FROM ml.prediction p
WHERE p.slot LIKE '%clf' AND ((p."values"->>'entry_pred_60m')::int = 1) <>
      ((p."values"->>'entry_prob_60m')::float >= CASE p.slot WHEN 'nox_clf' THEN 0.3894 ELSE 0.3183 END)
GROUP BY 1;
```

④가 0이 아니면 손 채점과 뷰가 다르게 센 행이다. 그 행을 보고 어느 쪽이 맞는지 research에 적는다(뷰는 모델 자신의 판단을 쓴다).

## 3. 현황판 확인 (SC-001·002·004·006)

| 확인 | 기대 |
|---|---|
| 모델 탭, 12-01 15:30 NOx | 맞춤 5 · 놓침 6 · 헛경보 21 · 채점 불가 69, 재현율 45%, 정밀도 19% |
| 모델 탭, 12-01 12:30 SOx | 맞춤 0 · 헛경보 3, 재현율 "계산 불가(실제 진입 없음)" (0%가 아님) |
| 커버리지 | 15:30 NOx 실제 진입 23 중 모델이 봄 11 · 상태 이상 10 · 이력 부족 2 |
| 사례 표 | 15:30 NOx 잡음 5행에 기준 비율·확률·30·60분 뒤 실제가 보인다 |
| 플랫폼 탭 | 12-01 실행들의 소요 시간·판정 분포가 ③과 같다 |
| "어제 놓친 위험과 이유" | 팀원이 SQL 없이 1분 안에 찾는다(SC-002) |
| 갱신 | 새 실행 뒤 40분 안에 현황판에 반영(SC-004) |

## 3-1. 수집·계약·에이전트·비용 대조

```sql
-- Athena (작업 그룹 tms-ops)
SELECT target_date, expected, missing_count, missing_rate FROM tms_ops.collect_daily ORDER BY target_date DESC LIMIT 7;   -- 원본 report.json과 같다
SELECT dt, kind, data_source, result, row_count, n_violations FROM tms_ops.pipeline_run WHERE dt >= '2026-12-01';            -- silver2/_runs 기록과 같다
SELECT activity_date, event, n, n_blocked, n_error FROM tms_ops.agent_daily ORDER BY activity_date DESC;                                                -- 102 배포 전이면 0행
SELECT cost_date, sum(cost_usd) FROM tms_ops.cost_daily GROUP BY cost_date ORDER BY cost_date DESC LIMIT 7;                                 -- 비용 탐색기(크레딧 전)와 같다
```

| 확인 | 기대 |
|---|---|
| 수집 탭 | 날짜별 누락률이 리포트와 같고, 1%를 넘은 날은 "목표 미달" 글자+색 |
| 데이터 계약 탭 | 실측·합성별 Silver·ML-ready 실행과 검사 통과·위반 |
| 에이전트 탭 | 102 배포 뒤 질문·차단·응답 시간. 배포 전이면 "기록 없음" |
| 플랫폼 탭 비용 | 서비스별 일 비용, 월 누계 vs 예산 $200 |
| 같은 날짜 재실행 | 수집 Lambda를 같은 날짜로 다시 돌려도 행이 늘지 않는다(덮어씀) |

## 4. 읽기 전용 확인 (SC-003)

`tms_ops_reader`로 접속해(배스천):

```sql
INSERT INTO ml.run (run_id, started_at, finished_at, rules_version, result) VALUES ('x', now(), now(), 'x', 'ok');  -- 실패: 권한 없음
SELECT count(*) FROM ml.decision;            -- 실패: 원본 테이블 권한 없음
CREATE TABLE ml.t (a int);                   -- 실패
SELECT count(*) FROM ml.v_ops_run;           -- 성공
```

## 5. 대시보드 백업 (코드로 남기기)

```bash
aws quicksight start-asset-bundle-export-job --aws-account-id 952900391026 --region ap-northeast-2 \
  --asset-bundle-export-job-id ops-$(date +%Y%m%d) --export-format QUICKSIGHT_JSON --include-all-dependencies \
  --resource-arns arn:aws:quicksight:ap-northeast-2:952900391026:dashboard/<대시보드 ID>
aws quicksight describe-asset-bundle-export-job ... --query DownloadUrl   # 5분 안에 받기
```

받은 묶음에 비밀번호·개인 이메일이 없는지 확인한 뒤 커밋한다.

## 7. B · 연기 라이브 탭 (2026-12-09, #138, R16)

| # | 무엇 | 누가 | 확인 |
|---|---|---|---|
| 1 | `tms-ops-dashboard` plan·apply: Glue 표 3개(`smoke_live_daily`·`smoke_event`·`smoke_viewers_5m`), Quick 데이터셋 3개 + 갱신 예약 3개, 수집 Lambda 코드·환경 변수 2개·권한 4문장 | 사람 | 추가 9 · 변경 2(Lambda 코드·역할 정책) 근처, 삭제 0 |
| 2 | 지난 기록: `aws lambda invoke --cli-read-timeout 900 --function-name tms-ops-collect --cli-binary-format raw-in-base64-out --payload '{"date":"2026-12-09"}' out.json` (12-09가 카메라 3대 첫날) | 사람 | `out.json`의 `failures`가 빈 목록, `smoke_*` 행 수가 0보다 크다 |
| 3 | Quick 데이터셋 `ops-smoke`·`ops-smoke-ev`·`ops-smoke-5m` "지금 새로 고침" (다음 날부터는 11:00 자동) | 사람 | 가져오기 성공 |
| 4 | `cd services/ops-dashboard/definition && ../../dashboard-load/.venv/bin/python deploy.py --dry-run` → `deploy.py` | 사람 | 탭 6개, "B · 연기 라이브"가 B · 수집 옆 |
| 5 | SC-008 대조 (아래 SQL, 작업 그룹 `tms-ops`) | 사람 | 탭 숫자와 같다 |

```sql
-- 카메라별 경보 수·송출 시간·송출 효율 (탭 "카메라별"과 같아야 한다)
SELECT camera, events_confirmed, broadcast_s, watched_broadcast_s,
       round(watched_broadcast_s / nullif(broadcast_s, 0), 3) AS eff
FROM tms_ops.smoke_live_daily WHERE dt = '2026-12-09' ORDER BY camera;
-- 경보 행 수가 위 events_confirmed와 같은가
SELECT camera, count(*) FROM tms_ops.smoke_event WHERE dt = '2026-12-09' GROUP BY camera;
```

- 원천 쪽 대조(선택): `aws s3 ls s3://smokestack-vision-live-952900391026/smoke-live/kooks1/events/`의 12-09 파일 수, CloudWatch `AWS/IVS LiveInputTime`(채널 ID, 1분, 합).
- 1분 IVS 지표는 15일 보관이라 지난 기록은 2주 안에 채운다.

## 6. 운영

- **RDS가 꺼진 동안**(`rds_enabled=false`): 갱신이 실패하고 현황판은 마지막 값을 보여 준다. 다시 켜면 다음 갱신에서 따라잡는다(되돌아보기 2일을 넘게 꺼졌으면 전체 갱신 한 번).
- **비밀번호 교체**: DB `ALTER ROLE`과 `put-secret-value`를 같이 바꾼다. 자동 교체는 걸지 않았다.
- **체험 종료 전**: 계속 쓸지, 사용자 수(작성자·보기)를 정한다. 안 쓰면 사용자를 정리하고 구독 해지를 검토한다(삭제 방지 해제 필요).
- **팀원·멘토 초대(US5)**: 작성자 1~2명, 나머지 보기 역할. 이때 IAM 사용자 관리자를 만들고 루트 관리 권한을 내린다(research R11).
