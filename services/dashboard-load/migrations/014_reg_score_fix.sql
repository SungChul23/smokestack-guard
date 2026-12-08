-- 회귀 채점 정의 바로잡기 (spec 019·020, #106 E 리뷰, 2026-12-07). 013의 ml.v_ops_model_score를 다시 만든다.
-- 칸 이름·형식·순서는 그대로 두고(CREATE OR REPLACE 허용 범위) 계산만 바꾸고, 보조 칸을 끝에 붙인다.
-- 1) reg_entry_tp/fp/fn/tn: 회귀는 정확히 +60분 비율을 예측하므로 정답을 actual_ratio_60m >= 90으로 한다.
--    대상: 지금 90% 미만이고 +60분 값이 확정된 행. (013은 분류 라벨 actual_entry_60m(+30 또는 +60)을 써서
--    +30분에만 90%를 넘고 +60분에 내려온 행이 회귀의 놓침으로 잡혔다)
-- 2) reg_abs_err_sum: 다른 회귀 칸과 같은 reg_scored 조건(013은 is_reg만 봐서 지금 비율이 없는 행이 MAE 분자에만 들어갔다)
-- 3) unscored: 분류 슬롯만 센다(013은 회귀 슬롯 행까지 세어 분류 표의 채점 불가가 부풀었다)
-- 4) (추가) reg_lbl_tp/fp/fn/tn: 분류 라벨(actual_entry_60m) 기준 보조 지표. 분류와 나란히 비교할 때만 쓴다.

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
  count(*) FILTER (WHERE x.is_clf AND o.actual_entry_60m IS NULL)::int AS unscored,
  count(*) FILTER (WHERE x.reg_scored)::int AS reg_n,
  coalesce(sum(abs(x.pred_ratio - o.actual_ratio_60m)) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_abs_err_sum,
  coalesce(sum((x.pred_ratio - o.actual_ratio_60m) ^ 2) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_sq_err_sum,
  coalesce(sum(x.pred_ratio - o.actual_ratio_60m) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_err_sum,
  coalesce(sum(abs(o.ratio_pct - o.actual_ratio_60m)) FILTER (WHERE x.reg_scored), 0)::double precision AS reg_naive_abs_err_sum,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio >= 90 AND o.actual_ratio_60m >= 90)::int AS reg_entry_tp,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio >= 90 AND o.actual_ratio_60m < 90)::int AS reg_entry_fp,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio < 90 AND o.actual_ratio_60m >= 90)::int AS reg_entry_fn,
  count(*) FILTER (WHERE x.reg_entry_scored AND x.pred_ratio < 90 AND o.actual_ratio_60m < 90)::int AS reg_entry_tn,
  -- ↓ 014에서 추가: 분류 라벨 기준 보조 지표(013의 reg_entry_* 정의)
  count(*) FILTER (WHERE x.reg_lbl_scored AND x.pred_ratio >= 90 AND o.actual_entry_60m)::int AS reg_lbl_tp,
  count(*) FILTER (WHERE x.reg_lbl_scored AND x.pred_ratio >= 90 AND NOT o.actual_entry_60m)::int AS reg_lbl_fp,
  count(*) FILTER (WHERE x.reg_lbl_scored AND x.pred_ratio < 90 AND o.actual_entry_60m)::int AS reg_lbl_fn,
  count(*) FILTER (WHERE x.reg_lbl_scored AND x.pred_ratio < 90 AND NOT o.actual_entry_60m)::int AS reg_lbl_tn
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
         x0.is_reg AND x0.pred_ratio IS NOT NULL AND o.actual_ratio_60m IS NOT NULL AND o.ratio_pct < 90 AS reg_entry_scored,
         x0.is_reg AND x0.pred_ratio IS NOT NULL AND o.actual_entry_60m IS NOT NULL AND o.ratio_pct < 90 AS reg_lbl_scored
) x
GROUP BY o.measured_at, p.item, p.slot, p.model_id;
