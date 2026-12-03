-- 추론 판정·예측 (spec 019 data-model §4). 화면용 복사본이고 정본은 결과 버킷 gold/다.
-- 최종 판정은 판정 단계(규칙 파일)가 정한다. 예측 칸의 상세 형식은 E의 추론 코드가 정하므로 values(jsonb)에 둔다.
-- 시각은 KST 벽시계 timestamp(시간대 없음). obs와 같다.

CREATE SCHEMA IF NOT EXISTS ml;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tms_inference') THEN
    CREATE ROLE tms_inference LOGIN;
  END IF;
  -- rds_iam은 RDS에만 있다. 로컬 테스트 DB에서는 건너뛴다.
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rds_iam') THEN
    GRANT rds_iam TO tms_inference;
  END IF;
END
$$;

-- 실행마다 1행 (FR-021)
CREATE TABLE IF NOT EXISTS ml.run (
  run_id            text PRIMARY KEY,
  as_of             timestamp,                   -- 기준 시각 (판정 대상의 가장 최근 슬롯)
  source_changed_at timestamptz,                 -- 처리한 수집기 상태의 last_changed_at
  started_at        timestamptz NOT NULL,
  finished_at       timestamptz NOT NULL,
  n_targets         integer NOT NULL DEFAULT 0,  -- 판정 대상(굴뚝·항목)
  n_eligible        integer NOT NULL DEFAULT 0,  -- 추론 조건 만족
  stage_counts      jsonb NOT NULL DEFAULT '{}', -- {단계: 수}
  slots             jsonb NOT NULL DEFAULT '{}', -- {slot: {model_id, status, rows, ms}}
  code_uri          text,
  rules_version     text NOT NULL,
  result            text NOT NULL CHECK (result IN ('ok', 'skipped_no_model', 'partial')),
  decisions_uri     text
);
CREATE INDEX IF NOT EXISTS run_as_of ON ml.run (as_of);

-- 최종 판정: (기준 시각, 굴뚝, 항목)마다 1행. 다시 실행하면 덮어쓴다 (FR-022)
CREATE TABLE IF NOT EXISTS ml.decision (
  measured_at    timestamp NOT NULL,
  stack_key      text NOT NULL,                  -- 지역|사업장|배출구 (ref.v_stack으로 사업장 연결)
  item           text NOT NULL CHECK (item IN ('nox', 'sox')),
  stage          text NOT NULL CHECK (stage IN ('정상', '주의', '경고', '위험', '초과', '판단 보류')),
  rule           text NOT NULL,                  -- 맞은 규칙 이름 (판정 이유)
  rules_version  text NOT NULL,
  ratio_pct      double precision,               -- 현재 비율 (상태 이상이면 null)
  entry_prob_60m double precision,               -- 분류 확률 (없으면 null)
  pred_ratio_60m double precision,               -- 회귀 예측값 (없으면 null)
  model_ids      jsonb NOT NULL DEFAULT '{}',    -- {slot: model_id}
  run_id         text NOT NULL REFERENCES ml.run (run_id),
  written_at     timestamptz NOT NULL,
  PRIMARY KEY (measured_at, stack_key, item)
);
CREATE INDEX IF NOT EXISTS decision_stack ON ml.decision (stack_key, item, measured_at);

-- 슬롯별 모델 응답: (기준 시각, 굴뚝, 항목, 슬롯)마다 1행
CREATE TABLE IF NOT EXISTS ml.prediction (
  measured_at timestamp NOT NULL,
  stack_key   text NOT NULL,
  item        text NOT NULL CHECK (item IN ('nox', 'sox')),
  slot        text NOT NULL CHECK (slot IN ('nox_clf', 'sox_clf', 'nox_reg', 'sox_reg')),
  run_id      text NOT NULL REFERENCES ml.run (run_id),
  model_id    text,
  "values"    jsonb NOT NULL DEFAULT '{}',       -- 응답 행 칸 그대로 (판정 칸이 있어도 참고로만)
  written_at  timestamptz NOT NULL,
  PRIMARY KEY (measured_at, stack_key, item, slot)
);

-- 예측 1행에 설명 여러 행 (기여도 큰 순 rank 1..)
CREATE TABLE IF NOT EXISTS ml.explanation (
  measured_at  timestamp NOT NULL,
  stack_key    text NOT NULL,
  item         text NOT NULL,
  slot         text NOT NULL,
  rank         smallint NOT NULL,
  feature      text NOT NULL,                    -- 피처 칼럼 이름 그대로 (화면 문구 매핑은 A·D)
  contribution double precision,
  value        double precision,
  PRIMARY KEY (measured_at, stack_key, item, slot, rank),
  FOREIGN KEY (measured_at, stack_key, item, slot) REFERENCES ml.prediction ON DELETE CASCADE
);

-- 단계 변경 알림을 (굴뚝, 항목, 기준 시각)마다 한 번만 (FR-024)
CREATE TABLE IF NOT EXISTS ml.alert_sent (
  stack_key   text NOT NULL,
  item        text NOT NULL,
  measured_at timestamp NOT NULL,
  prev_stage  text NOT NULL,
  stage       text NOT NULL,
  rule        text NOT NULL,
  run_id      text NOT NULL,
  sent_at     timestamptz NOT NULL,
  PRIMARY KEY (stack_key, item, measured_at)
);

-- 예측-실제 연결 (FR-026, research R13). 라벨 정의는 학습과 같다:
--   진입 = +30·+60분 중 하나라도 비율 ≥ 90, 60분 뒤 비율 = +60분 값. 관측이 없으면 null.
CREATE OR REPLACE VIEW ml.v_decision_outcome AS
SELECT
  d.measured_at, d.stack_key, d.item, d.stage, d.rule, d.rules_version,
  d.ratio_pct, d.entry_prob_60m, d.pred_ratio_60m, d.model_ids, d.run_id,
  a30.ratio_pct AS actual_ratio_30m,
  a60.ratio_pct AS actual_ratio_60m,
  CASE WHEN a30.ratio_pct IS NULL AND a60.ratio_pct IS NULL THEN NULL
       ELSE GREATEST(a30.ratio_pct, a60.ratio_pct) END AS actual_max_ratio_60m,
  CASE WHEN a30.ratio_pct >= 90 OR a60.ratio_pct >= 90 THEN true
       WHEN a30.ratio_pct IS NOT NULL AND a60.ratio_pct IS NOT NULL THEN false
       ELSE NULL END AS actual_entry_60m
FROM ml.decision d
LEFT JOIN obs.measurement_30m a30
  ON a30.stack_key = d.stack_key AND a30.item = d.item AND a30.measured_at = d.measured_at + interval '30 minutes'
LEFT JOIN obs.measurement_30m a60
  ON a60.stack_key = d.stack_key AND a60.item = d.item AND a60.measured_at = d.measured_at + interval '60 minutes';

GRANT USAGE ON SCHEMA ml, ref, obs TO tms_inference;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ml TO tms_inference;
GRANT SELECT ON ALL TABLES IN SCHEMA ref, obs TO tms_inference;
GRANT USAGE ON SCHEMA ml TO tms_app;
GRANT SELECT ON ALL TABLES IN SCHEMA ml TO tms_app;
