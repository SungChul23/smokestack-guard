-- 301: 에이전트 대화 상태 저장 (spec 323, D 작성 2026-12-02).
-- 번호는 D 대역(301~400, spec 번호와 같은 대역)을 쓴다. 0xx는 A가 쓴다(009~012에서 두 번 겹쳐 2026-12-03 옮김). migrate는 파일 이름 전체를 버전으로, 적용 안 된 것만 이름순으로 적용한다
--
-- 004가 만든 app.conversation·app.message·app.query_log에 칸만 더한다(새 표 없음 → 004의 GRANT로 tms_app이 그대로 읽고 쓴다).
-- 여러 번 실행해도 안전하다(IF NOT EXISTS). 되돌릴 필요가 있으면 칸을 남겨 둬도 기존 기능은 그대로다.
--
-- conversation.next_seq : 다음 턴 번호. 서버가 UPDATE … RETURNING으로 질문·답 두 번호를 한 번에 받는다(같은 대화 동시 요청에도 번호가 겹치지 않음).
-- conversation.state    : 대화 상태(직전 대상·기간·물질·도구, 최근 본 대상 최대 5). 모양은 specs/d-analytics/323-agent-conversation-state/data-model.md
-- conversation.title    : 첫 질문(개인정보 가림) 60자. 후속 '내 최근 대화' 목록에서 대화를 고를 때 쓴다.
-- query_log.conversation_id : 질의 기록과 대화를 잇는다(로컬·저장 꺼짐이면 NULL).
-- 보존 1달: 정리 SQL은 data-model.md(실행 방식은 2026-12-17 발표 뒤 정한다).

ALTER TABLE app.conversation ADD COLUMN IF NOT EXISTS next_seq integer NOT NULL DEFAULT 0;
ALTER TABLE app.conversation ADD COLUMN IF NOT EXISTS state jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE app.conversation ADD COLUMN IF NOT EXISTS title text;

CREATE INDEX IF NOT EXISTS conversation_user_last_idx ON app.conversation (user_sub, last_at DESC);

ALTER TABLE app.query_log ADD COLUMN IF NOT EXISTS conversation_id text;
