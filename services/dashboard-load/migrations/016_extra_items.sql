-- 관측 표 물질 7개로 (spec 023, #132).
-- Silver(tms_silver2.ktms)가 정제하는 물질 전체를 대시보드에 보여 주기 위해 item 제약만 넓힌다.
-- 기본 키 (stack_key, item, measured_at)와 인덱스는 그대로다(research R2·R7).
-- 물질 목록은 load.ITEMS, dashboard-api ALL_ITEMS와 같은 순서로 둔다(시험이 맞춰 본다).
-- 003의 이름 없는 CHECK는 PostgreSQL 기본 이름 measurement_30m_item_check를 갖는다.

ALTER TABLE obs.measurement_30m DROP CONSTRAINT IF EXISTS measurement_30m_item_check;
ALTER TABLE obs.measurement_30m ADD CONSTRAINT measurement_30m_item_check
  CHECK (item IN ('nox', 'sox', 'tsp', 'hcl', 'co', 'nh3', 'hf')) NOT VALID;
ALTER TABLE obs.measurement_30m VALIDATE CONSTRAINT measurement_30m_item_check;
