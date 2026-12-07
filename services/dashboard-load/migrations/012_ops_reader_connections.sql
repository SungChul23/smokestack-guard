-- 팀 운영 현황판 (spec 020): tms_ops_reader 동시 접속 한도 5 → 20.
-- Quick은 데이터셋마다 접속을 따로 연다. RDS 데이터셋 5개가 처음 가져오기를 동시에 하면서
-- "too many connections for role tms_ops_reader"로 실패했다(2026-12-02). 30분 증분 갱신도 겹치므로 여유를 둔다.
ALTER ROLE tms_ops_reader CONNECTION LIMIT 20;
