-- 304: 리포트 PDF 'AI 요약' 저장 (spec 322 AI 자리, D 작성 2026-12-07). D 대역(301~400).
-- 같은 리포트(화면이 보낸 숫자·기간이 같고, 굴뚝별 최신 AI 판정 시각·단계, 모델, 지시문이 같음)를 다시 뽑으면 저장한 요약을 그대로 돌려준다(모델 호출 없음).
-- 판정이 새로 나오거나 진행 중인 기간에 자료가 더 들어오면 열쇠가 바뀌어 새로 만든다. 성공한 요약만 저장한다(실패는 다시 시도하게).
-- 리포트 숫자는 공개 자료라 사용자끼리 함께 쓴다(사용자 칸 없음). 30일 지난 것은 읽지 않는다(정리 SQL은 발표 뒤).
-- 여러 번 실행해도 안전하다(IF NOT EXISTS). 이 표가 없어도 서버는 저장 없이 동작한다(지금과 같음).

CREATE TABLE IF NOT EXISTS app.report_ai_cache (
  cache_key  text PRIMARY KEY,             -- sha256(화면이 보낸 리포트 숫자 + 판정 시각·단계 + 모델 + 지시문 판)
  result     jsonb NOT NULL,               -- summary·forecasts·model·generated_at·basis_at·target (화면에 돌려준 모양 그대로)
  created_at timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE, DELETE ON app.report_ai_cache TO tms_app;
