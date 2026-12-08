-- 회귀 슬롯 6개 체제와 회귀 채점 (spec 019·020, 2026-12-04).
-- 1) ml.prediction.slot에 변화량 회귀 슬롯 2개(nox_delta_reg, sox_delta_reg)를 허용한다. 이전 CHECK는 4개만 허용해 저장이 실패한다.
-- 2) ml.v_ops_model_score 끝에 회귀 채점 칸을 붙인다(CREATE OR REPLACE는 기존 칸 순서를 지키고 뒤에만 더할 수 있다).
--    · reg_sq_err_sum  : Σ(예측 − 60분 뒤 실제)²  → RMSE = sqrt(reg_sq_err_sum / reg_n)
--    · reg_err_sum     : Σ(예측 − 60분 뒤 실제)    → 편향 = reg_err_sum / reg_n (양수면 높게 예측)
--    · reg_naive_abs_err_sum : Σ|지금 비율 − 60분 뒤 실제| (같은 행, "그대로 간다" 기준선) → 모델 MAE가 이보다 작아야 쓸모가 있다
--    · reg_entry_tp/fp/fn/tn : 지금 90% 미만인 행만, 예측 ≥ 90을 "진입 예측"으로 보고 actual_entry_60m과 비교(분류와 같은 조건)

ALTER TABLE ml.prediction DROP CONSTRAINT IF EXISTS prediction_slot_check;
ALTER TABLE ml.prediction ADD CONSTRAINT prediction_slot_check
  CHECK (slot IN ('nox_clf', 'sox_clf', 'nox_reg', 'sox_reg', 'nox_delta_reg', 'sox_delta_reg'));

CREATE OR REPLACE VIEW ml.v_ops_model_score AS
SELECT
  o.measured_at,
  o.measured_at::date AS measured_date,
  p.item,
  p.slot,
  p.model_id,
  max((p."values"->>'threshold')::double precision) AS threshold,
  count(*)::int AS n_pred,
  count(*) FILTER (WHERE x.is_clf AND x.pred_entry AND o.actual_entry_60m)::int AS tp,
  count(*) FILTER (WHERE x.is_clf AND NOT x.pred_entry AND o.actual_entry_60m IS FALSE)::int AS tn,
  count(*) FILTER (WHERE x.is_clf AND x.pred_entry AND o.actual_entry_60m IS FALSE)::int AS fp,
  count(*) FILTER (WHERE x.is_clf AND NOT x.pred_entry AND o.actual_entry_60m)::int AS fn,
  count(*) FILTER (WHERE o.actual_entry_60m IS NULL)::int AS unscored,
  count(*) FILTER (WHERE x.reg_scored)::int AS reg_n,
  coalesce(sum(abs(x.pred_ratio - o.actual_ratio_60m)) FILTER (WHERE x.is_reg), 0)::double precision AS reg_abs_err_sum,
  -- ↓ 013에서 추가
  coalesce(sum((x.pred_ratio - o.actual_ratio_60m) ^ 2) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_sq_err_sum,
  coalesce(sum(x.pred_ratio - o.actual_ratio_60m) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_err_sum,
  coalesce(sum(abs(o.ratio_pct - o.actual_ratio_60m)) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_naive_abs_err_sum,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio >= 90 AND o.actual_entry_60m)::int AS reg_entry_tp,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio >= 90 AND NOT o.actual_entry_60m)::int AS reg_entry_fp,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio < 90 AND o.actual_entry_60m)::int AS reg_entry_fn,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio < 90 AND NOT o.actual_entry_60m)::int AS reg_entry_tn
FROM ml.prediction p
JOIN ml.v_decision_outcome o USING (measured_at, stack_key, item)
CROSS JOIN LATERAL (
  SELECT p.slot LIKE '%\_clf' AS is_clf,
         p.slot LIKE '%\_reg' AS is_reg,
         coalesce((p."values"->>'entry_pred_60m')::int, 0) = 1 AS pred_entry,
         (p."values"->>'pred_ratio_60m')::double precision AS pred_ratio
) x0
CROSS JOIN LATERAL (
  SELECT x0.*,
         -- 기준선(지금 비율)이 없는 행은 회귀 대상이 아니다(회귀 슬롯은 피처가 있는 행만 받는다)
         x0.is_reg AND x0.pred_ratio IS NOT NULL AND o.actual_ratio_60m IS NOT NULL AND o.ratio_pct IS NOT NULL AS reg_scored,
         x0.is_reg AND x0.pred_ratio IS NOT NULL AND o.actual_entry_60m IS NOT NULL AND o.ratio_pct < 90 AS reg_entry_scored
) x
GROUP BY o.measured_at, p.item, p.slot, p.model_id;
