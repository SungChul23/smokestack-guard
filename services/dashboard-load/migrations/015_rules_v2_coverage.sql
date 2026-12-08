-- 판정 규칙 v2 대응 (spec 019·020, #123·#124, 2026-12-07). 011의 ml.v_ops_coverage를 다시 만든다(칸 이름·형식·순서 그대로).
-- v2는 판단 보류 규칙 이름이 status_not_ok → observation_invalid로 바뀌고 insufficient_history가 없어졌다(이력이 부족해도 실측으로 판정).
-- 과거 판정 행은 v1 이름 그대로라 두 이름을 모두 처리한다.
-- · 상태 이상: status_not_ok(v1) 또는 observation_invalid(v2). 그대로 두면 v2 행이 "모델 없음"으로 잘못 잡힌다.
-- · 이력 부족: v1 행만 생긴다. v2에서 이력 부족·슬롯 실패로 모델 결과가 없는 행은 "모델 없음"으로 센다.
-- AI 사전 경고(rule = model_entry)는 ml.v_ops_cases의 rule 칸으로 이미 거를 수 있어 뷰를 더하지 않는다.
CREATE OR REPLACE VIEW ml.v_ops_coverage AS
SELECT
  o.measured_at,
  o.measured_at::date AS measured_date,
  o.item,
  CASE WHEN o.entry_prob_60m IS NOT NULL THEN '모델이 봄'
       WHEN o.rule IN ('status_not_ok', 'observation_invalid') THEN '상태 이상'
       WHEN o.rule = 'insufficient_history' THEN '이력 부족'
       ELSE '모델 없음' END AS reason,
  count(*)::int AS n_entered,
  count(*) FILTER (WHERE coalesce((p."values"->>'entry_pred_60m')::int, 0) = 1)::int AS n_caught
FROM ml.v_decision_outcome o
LEFT JOIN ml.prediction p
  ON p.measured_at = o.measured_at AND p.stack_key = o.stack_key AND p.item = o.item AND p.slot = o.item || '_clf'
WHERE o.actual_entry_60m AND (o.ratio_pct < 90 OR o.ratio_pct IS NULL)
GROUP BY 1, 2, 3, 4;
