-- 추론 코드(E PR #100) 응답의 SHAP·이력 칸 (spec 019 data-model §4, 2026-12-01).
-- 응답 행: shap = {status, contribution_unit, base_value, raw_margin, top3: [{feature, value, value_unit, contribution}]},
--          history_cohort = complete | partial (SOx 부분 이력)
-- 분류의 contribution_unit은 log_odds다(확률 %가 아님). 회귀는 ratio_pct(identity objective).

ALTER TABLE ml.prediction ADD COLUMN IF NOT EXISTS history_cohort    text;             -- complete · partial
ALTER TABLE ml.prediction ADD COLUMN IF NOT EXISTS shap_status       text;             -- available · unsupported_model
ALTER TABLE ml.prediction ADD COLUMN IF NOT EXISTS contribution_unit text;             -- log_odds · ratio_pct · raw_margin
ALTER TABLE ml.prediction ADD COLUMN IF NOT EXISTS base_value        double precision; -- 출발점 (bias)
ALTER TABLE ml.prediction ADD COLUMN IF NOT EXISTS raw_margin        double precision; -- 출발점 + 모든 피처 기여 (분류는 시그모이드 전)

ALTER TABLE ml.explanation ADD COLUMN IF NOT EXISTS value_unit text;                   -- % · %p · count · …
