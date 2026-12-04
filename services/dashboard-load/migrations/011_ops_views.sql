-- 팀 운영 현황판 (spec 020 data-model §2~§7, contracts/ops-datasets.md).
-- 현황판(AWS Quick Sight)이 읽는 집계 뷰와 읽기 전용 계정. 계산 규칙은 이 뷰 한 곳에만 둔다(SQL 기준선과 같게, research R5).
--
-- 계정 tms_ops_reader는 다른 계정과 달리 **비밀번호 로그인**이다. Quick은 RDS PostgreSQL의 IAM 인증을 받지 않는다(research R3).
-- 여기서는 비밀번호 없이 만든다(로그인 불가 상태로 시작). 비밀번호는 사람이 ALTER ROLE로 넣고,
-- 같은 값을 Secrets Manager 비밀 tms/ops-dashboard/db-reader에 넣는다. 값은 저장소 어디에도 쓰지 않는다.
-- 권한은 아래 뷰 SELECT만 준다(원본 테이블 권한 없음). 뷰는 이 마이그레이션을 실행한 관리자 소유라 뷰만으로 읽힌다.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tms_ops_reader') THEN
    CREATE ROLE tms_ops_reader LOGIN CONNECTION LIMIT 5;
  END IF;
END
$$;

-- 권한이 실수로 늘어도 쓰기는 실패하게 (SC-003)
ALTER ROLE tms_ops_reader SET default_transaction_read_only = on;

GRANT USAGE ON SCHEMA ml TO tms_ops_reader;

-- ── 모델 채점 (data-model §2) ───────────────────────────────────────────────────────────
-- 회차 × 항목 × 슬롯 × 모델 한 행. 진입 예측은 모델 응답의 entry_pred_60m(모델이 자기 임계값으로 정함)을 쓴다.
-- 정답은 019 ml.v_decision_outcome.actual_entry_60m(+30·+60분 중 하나라도 ≥ 90, 학습 라벨과 같음)을 그대로 쓴다.
-- 재현율·정밀도는 현황판에서 기간 합계로 계산한다(회차별 비율을 평균내지 않는다).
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
  count(*) FILTER (WHERE x.is_reg AND x.pred_ratio IS NOT NULL AND o.actual_ratio_60m IS NOT NULL)::int AS reg_n,
  coalesce(sum(abs(x.pred_ratio - o.actual_ratio_60m)) FILTER (WHERE x.is_reg), 0)::double precision AS reg_abs_err_sum
FROM ml.prediction p
JOIN ml.v_decision_outcome o USING (measured_at, stack_key, item)
CROSS JOIN LATERAL (
  SELECT p.slot LIKE '%\_clf' AS is_clf,
         p.slot LIKE '%\_reg' AS is_reg,
         coalesce((p."values"->>'entry_pred_60m')::int, 0) = 1 AS pred_entry,
         (p."values"->>'pred_ratio_60m')::double precision AS pred_ratio
) x
GROUP BY o.measured_at, p.item, p.slot, p.model_id;

-- ── 모델 커버리지 (data-model §3) ─────────────────────────────────────────────────────────
-- 기준 시각에 90% 미만(또는 상태 이상으로 비율 없음)이었고 60분 안에 실제 진입한 판정만. 이미 90 이상인 행은 분류 대상이 아니라 뺀다.
CREATE OR REPLACE VIEW ml.v_ops_coverage AS
SELECT
  o.measured_at,
  o.measured_at::date AS measured_date,
  o.item,
  CASE WHEN o.entry_prob_60m IS NOT NULL THEN '모델이 봄'
       WHEN o.rule = 'status_not_ok' THEN '상태 이상'
       WHEN o.rule = 'insufficient_history' THEN '이력 부족'
       ELSE '모델 없음' END AS reason,
  count(*)::int AS n_entered,
  count(*) FILTER (WHERE coalesce((p."values"->>'entry_pred_60m')::int, 0) = 1)::int AS n_caught
FROM ml.v_decision_outcome o
LEFT JOIN ml.prediction p
  ON p.measured_at = o.measured_at AND p.stack_key = o.stack_key AND p.item = o.item AND p.slot = o.item || '_clf'
WHERE o.actual_entry_60m AND (o.ratio_pct < 90 OR o.ratio_pct IS NULL)
GROUP BY 1, 2, 3, 4;

-- ── 사례 목록 (data-model §4) ────────────────────────────────────────────────────────────
-- 잡음·놓침·헛경보·못 봄만 남긴다(전체 판정의 1% 안팎). 사업장명은 공개 데이터라 현황판에 보여도 된다.
CREATE OR REPLACE VIEW ml.v_ops_cases AS
SELECT *
FROM (
  SELECT
    o.measured_at,
    o.measured_at::date AS measured_date,
    o.item,
    CASE
      WHEN x.pred_entry AND o.actual_entry_60m THEN '잡음'
      WHEN o.entry_prob_60m IS NOT NULL AND NOT x.pred_entry AND o.actual_entry_60m THEN '놓침'
      WHEN x.pred_entry AND o.actual_entry_60m IS FALSE THEN '헛경보'
      WHEN o.entry_prob_60m IS NULL AND (o.ratio_pct < 90 OR o.ratio_pct IS NULL) AND o.actual_entry_60m THEN '못 봄'
    END AS case_type,
    o.stack_key,
    split_part(o.stack_key, '|', 1) AS region,
    split_part(o.stack_key, '|', 2) AS facility,
    split_part(o.stack_key, '|', 3) AS stack_no,
    p.model_id,
    p.slot,
    o.stage,
    o.rule,
    o.ratio_pct,
    o.entry_prob_60m,
    o.actual_ratio_30m,
    o.actual_ratio_60m
  FROM ml.v_decision_outcome o
  LEFT JOIN ml.prediction p
    ON p.measured_at = o.measured_at AND p.stack_key = o.stack_key AND p.item = o.item AND p.slot = o.item || '_clf'
  CROSS JOIN LATERAL (SELECT coalesce((p."values"->>'entry_pred_60m')::int, 0) = 1 AS pred_entry) x
) c
WHERE c.case_type IS NOT NULL;

-- ── 판정 분포 (data-model §5) ────────────────────────────────────────────────────────────
CREATE OR REPLACE VIEW ml.v_ops_stage AS
SELECT measured_at, measured_at::date AS measured_date, item, stage, count(*)::int AS n
FROM ml.decision
GROUP BY measured_at, item, stage;

-- ── 실행 (data-model §6) ─────────────────────────────────────────────────────────────────
-- 같은 칸을 다시 돌린 실행도 각각 한 행. 시각은 KST 벽시계로 바꿔 보낸다(obs·ml의 measured_at과 같은 기준).
CREATE OR REPLACE VIEW ml.v_ops_run AS
SELECT
  r.run_id,
  r.as_of,
  r.as_of::date AS run_date,
  (r.started_at AT TIME ZONE 'Asia/Seoul') AS started_at,
  (r.finished_at AT TIME ZONE 'Asia/Seoul') AS finished_at,
  extract(epoch FROM r.finished_at - r.started_at)::double precision AS duration_s,
  (SELECT coalesce(sum((v->>'ms')::int), 0) FROM jsonb_each(r.slots) AS e(k, v))::int AS invoke_ms,
  (SELECT count(*) FROM jsonb_each(r.slots) AS e(k, v) WHERE v->>'status' = 'ok')::int AS n_slots_ok,
  r.n_targets,
  r.n_eligible,
  coalesce((r.stage_counts->>'판단 보류')::int, 0) AS n_hold,
  r.result,
  r.rules_version
FROM ml.run r;

GRANT SELECT ON ml.v_ops_model_score, ml.v_ops_coverage, ml.v_ops_cases, ml.v_ops_stage, ml.v_ops_run TO tms_ops_reader;
