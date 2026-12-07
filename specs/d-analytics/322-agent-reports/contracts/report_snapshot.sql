-- 리포트 스냅샷 표(spec 322, 결정 2026-12-01: 전국 일일 리포트는 일일 배치로 미리 만들어 둔다).
-- A에게 요청: services/dashboard-load/migrations 다음 번호 파일로 넣어 적용해 주세요(에이전트 코드는 이 표가 없으면 저장 없이 계산만 한다).
-- 한 행 = 리포트 하나(종류 · 범위 · 기간 시작). 내용은 도구 결과(ToolResult.to_dict) JSON 그대로이고, 전국 일일은 전체 굴뚝 행을 담는다(CSV 전체 내려받기용).
CREATE TABLE IF NOT EXISTS app.report_snapshot (
  kind            text        NOT NULL,                 -- 'daily' (지금은 전국 일일만)
  scope_key       text        NOT NULL,                 -- 'national'
  period_start    timestamp   NOT NULL,                 -- KST 0시(측정 시각과 같은 기준)
  period_end      timestamp   NOT NULL,
  as_of           timestamp,                            -- 만들 때의 마지막 수신 칸
  payload         jsonb       NOT NULL,                 -- 결과 전체(요약 섹션 + 굴뚝별 행)
  semantic_version text       NOT NULL DEFAULT 'v1',
  created_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, scope_key, period_start)
);

-- 앱(tms_app)은 없는 날짜를 그 자리에서 만들어 저장하고, 배치는 매일 덮어쓴다.
GRANT SELECT, INSERT, UPDATE ON app.report_snapshot TO tms_app;
