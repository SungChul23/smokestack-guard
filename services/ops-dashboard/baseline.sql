-- 팀 운영 현황판 기준선 (spec 020 quickstart §2·§3-1). 현황판 숫자와 이 결과가 같아야 한다(SC-001).
-- 기대값은 2026-12-01 손 채점(019 research R16·R17)이다. 사업장명 없이 숫자만 적는다(저장소가 Public).

-- ══ RDS (관리자 계정, 배스천) ══════════════════════════════════════════════════════════

-- ① 모델 채점
--   기대: 15:30 nox_clf N4.1-C → tp 5 · tn 1579 · fn 6 · fp 21 · unscored 69  (재현율 5/11 = 45%, 정밀도 5/26 = 19%)
--         12:30 sox_clf S3-C   → tp 0 · fp 3                                  (재현율 계산 불가: 실제 진입 0)
SELECT measured_at, slot, model_id, n_pred, tp, tn, fn, fp, unscored
FROM ml.v_ops_model_score
WHERE measured_at IN ('2026-12-01 12:30', '2026-12-01 15:30') AND slot LIKE '%clf'
ORDER BY 1, 2;

-- ①-b 회귀 진입 채점 정의(014): 주 정답은 +60분 비율 ≥ 90, 보조(reg_lbl_*)는 분류 라벨(+30 또는 +60분 ≥ 90).
--   기대: 슬롯마다 reg_entry_tp + reg_entry_fn ≤ reg_lbl_tp + reg_lbl_fn 근처(+30분에만 진입한 행이 주 정답에서 빠진다),
--         분류 슬롯 행의 reg_* 칸과 회귀 슬롯 행의 tp·fp·fn·tn·unscored는 모두 0
SELECT slot, model_id, sum(reg_n) AS n, sum(reg_entry_tp) tp, sum(reg_entry_fp) fp, sum(reg_entry_fn) fn,
       sum(reg_lbl_tp) lbl_tp, sum(reg_lbl_fp) lbl_fp, sum(reg_lbl_fn) lbl_fn,
       sum(tp + fp + fn + unscored) FILTER (WHERE slot LIKE '%reg') AS clf_cells_on_reg_rows
FROM ml.v_ops_model_score WHERE measured_at >= '2026-12-04 15:30' GROUP BY 1, 2 ORDER BY 1, 2;

-- ② 커버리지
--   기대: 15:30 nox → 모델이 봄 11 (n_caught 5) · 상태 이상 10 · 이력 부족 2
SELECT reason, n_entered, n_caught
FROM ml.v_ops_coverage
WHERE measured_at = '2026-12-01 15:30' AND item = 'nox'
ORDER BY 1;

-- ③ 판정 분포
--   기대: 15:30 합계 판단 보류 1480 · 정상 2443 · 주의 94 · 경고 51 · 위험 11 · 초과 2
SELECT stage, sum(n) FROM ml.v_ops_stage WHERE measured_at = '2026-12-01 15:30' GROUP BY 1 ORDER BY 1;

-- ④ 진입 예측 정의 대조: 뷰는 모델 응답 entry_pred_60m을 쓰고, 손 채점은 반올림 임계값(0.3894·0.3183)을 썼다.
--   기대: 0행. 행이 나오면 그 행을 보고 research에 적는다(뷰가 모델 자신의 판단을 따른다).
SELECT p.slot, count(*)
FROM ml.prediction p
WHERE p.slot LIKE '%clf'
  AND ((p."values"->>'entry_pred_60m')::int = 1)
      <> ((p."values"->>'entry_prob_60m')::float8 >= CASE p.slot WHEN 'nox_clf' THEN 0.3894 ELSE 0.3183 END)
GROUP BY 1;

-- ⑤ 실행
--   기대: 12-01 실행들의 소요 시간이 상태 머신 기록과 같다(예: 15:30 칸 168초)
SELECT run_id, as_of, duration_s, invoke_ms, n_slots_ok, n_hold, result FROM ml.v_ops_run ORDER BY started_at;

-- ══ Athena (작업 그룹 tms-ops) ══════════════════════════════════════════════════════════

-- ⑥ 수집 누락률: 원본 reports/missing_rate/date=…/report.json의 slots.missing_count와 같다
SELECT target_date, expected, missing_count, missing_rate FROM tms_ops.collect_daily ORDER BY target_date DESC LIMIT 7;

-- ⑦ Silver·계약 검사: silver2/_runs 기록과 같다
--   기대(12-01 KST): 실측 Silver row_count 518558 · duplicate_keys 0, 합성 ML-ready 검사 passed · 위반 0
SELECT dt, kind, data_source, table_name, result, row_count, duplicate_keys, n_violations, mode
FROM tms_ops.pipeline_run WHERE dt >= '2026-12-01' ORDER BY started_at;

-- ⑧ 에이전트: 102 배포 전이면 0행
SELECT activity_date, event, n, n_blocked, n_error, latency_ms_p95 FROM tms_ops.agent_daily ORDER BY activity_date DESC;

-- ⑨ 비용: 비용 탐색기(크레딧 빼기 전)와 같다
SELECT cost_date, round(sum(cost_usd), 2) FROM tms_ops.cost_daily GROUP BY cost_date ORDER BY cost_date DESC LIMIT 7;
