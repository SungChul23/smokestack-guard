-- 302: 에이전트 대화 보고 뷰 (spec 323 계약 7절, D 작성 2026-12-03). D 대역(301~400). 301 다음에 적용된다(이름순)
-- QuickSight 같은 BI 도구가 jsonb를 풀지 않고 바로 집계하게 한 줄 한 턴·한 줄 한 신호·한 줄 하루로 펼친다.
-- 원본 표(app.message·app.query_log·app.conversation)는 바꾸지 않는다. 뷰라서 몇 번 실행해도 안전하다(CREATE OR REPLACE).
-- 개인정보: 사용자는 해시(user_sub_hash)만, 질문은 가린 글(question_masked)만 보인다. Cognito sub 원문은 뷰에 없다.
-- 읽기 전용 역할 tms_report(로그인 없음)에 뷰 SELECT만 준다. 로그인 사용자(QuickSight용)는 A가 만들어 이 역할을 준다.
-- 시각은 KST 벽시계(Asia/Seoul).

-- ① 답 한 턴 = 한 줄 (자유 입력·카드·차단 모두. 운영 로그인 대화만 저장된다)
CREATE OR REPLACE VIEW app.v_agent_turn AS
SELECT
  a.conversation_id,
  a.seq                                                         AS answer_seq,
  a.seq / 2                                                     AS turn_no,
  (a.created_at AT TIME ZONE 'Asia/Seoul')                      AS answered_at_kst,
  (a.created_at AT TIME ZONE 'Asia/Seoul')::date                AS day_kst,
  q.user_sub_hash,
  q.request_id,
  COALESCE(a.evidence->>'route', q.route)                       AS route,          -- ask | card | blocked
  u.evidence->>'source'                                         AS source,         -- ask | help | starter | next | drawer | model(폼) | pick(후보) …
  a.status,                                                                         -- ok | form | needs_input | partial | unavailable | apology | refused | blocked | smalltalk
  a.evidence->'plan'->>'card'                                   AS tool,
  a.evidence->'result'->>'status'                               AS result_status,
  CASE WHEN jsonb_typeof(a.evidence->'parts') = 'array' THEN jsonb_array_length(a.evidence->'parts')
       WHEN jsonb_typeof(a.evidence->'result') = 'object' THEN 1 ELSE 0 END AS n_results,
  a.evidence->>'lead_by'                                        AS lead_by,        -- model | template | null(연결 요약 없음)
  jsonb_typeof(a.evidence->'form') = 'object'                   AS asked_form,
  jsonb_typeof(a.evidence->'pick'->'options') = 'array'         AS asked_pick,
  -- 반응 신호(검토 후보, 계약 6절): 다음 행동으로 본 '원한 답이 아니었을 수 있음'
  COALESCE(jsonb_array_length(CASE WHEN jsonb_typeof(a.evidence->'signals') = 'array' THEN a.evidence->'signals' END), 0) AS n_signals,
  (SELECT string_agg(DISTINCT s->>'kind', ',') FROM jsonb_array_elements(CASE WHEN jsonb_typeof(a.evidence->'signals') = 'array' THEN a.evidence->'signals' ELSE '[]'::jsonb END) s) AS signal_kinds,
  -- 문제 분류(한 줄 한 값, 우선순위 순): 모델 실패 > 사과 > 반응 신호 > 정상
  CASE WHEN a.status IN ('unavailable', 'partial') THEN 'model_down'
       WHEN a.status = 'apology' THEN 'apology'
       WHEN jsonb_typeof(a.evidence->'signals') = 'array' AND jsonb_array_length(a.evidence->'signals') > 0 THEN 'signal'
       ELSE 'none' END                                          AS problem,
  (q.latency_ms->>'total')::numeric                             AS latency_ms,
  (q.tokens->>'in')::numeric                                    AS tokens_in,
  (q.tokens->>'out')::numeric                                   AS tokens_out,
  (q.tokens->>'cache_read')::numeric                            AS tokens_cache_read,
  (SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(q.interpretation) = 'array' THEN q.interpretation ELSE '[]'::jsonb END) i
     WHERE i->>'purpose' IN ('tool_choice', 'compose', 'law_summary'))  AS bedrock_model_calls,
  (SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(q.interpretation) = 'array' THEN q.interpretation ELSE '[]'::jsonb END) i
     WHERE i->>'purpose' LIKE 'guardrail%')                      AS guardrail_calls,
  (SELECT string_agg(DISTINCT i->>'error', ',') FROM jsonb_array_elements(CASE WHEN jsonb_typeof(q.interpretation) = 'array' THEN q.interpretation ELSE '[]'::jsonb END) i
     WHERE i ? 'error')                                          AS model_error,
  q.question_masked
FROM app.message a
LEFT JOIN app.message u ON u.conversation_id = a.conversation_id AND u.seq = a.seq - 1 AND u.role = 'user'
LEFT JOIN app.query_log q ON q.request_id = a.evidence->>'request_id'
WHERE a.role = 'assistant';

-- ② 반응 신호 한 개 = 한 줄 (종류별 추이)
CREATE OR REPLACE VIEW app.v_agent_signal AS
SELECT
  t.conversation_id, t.answer_seq, t.day_kst, t.user_sub_hash, t.route, t.tool, t.status,
  s->>'kind' AS kind,                 -- refined | card_after | abandoned | rephrase | new_chat
  s->>'from' AS from_tool, s->>'to' AS to_tool, s->>'asked' AS asked,
  (s->>'at')::timestamptz AT TIME ZONE 'Asia/Seoul' AS at_kst,
  t.question_masked
FROM app.v_agent_turn t
JOIN app.message a ON a.conversation_id = t.conversation_id AND a.seq = t.answer_seq
CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a.evidence->'signals') = 'array' THEN a.evidence->'signals' ELSE '[]'::jsonb END) s;

-- ③ 하루 = 한 줄 (지표 카드용)
CREATE OR REPLACE VIEW app.v_agent_daily AS
SELECT
  day_kst,
  count(*)                                                       AS turns,
  count(DISTINCT user_sub_hash)                                  AS users,
  count(DISTINCT conversation_id)                                AS conversations,
  count(*) FILTER (WHERE route = 'ask')                          AS ask_turns,
  count(*) FILTER (WHERE route = 'card')                         AS card_turns,
  count(*) FILTER (WHERE route = 'blocked')                      AS blocked_turns,
  count(*) FILTER (WHERE problem = 'model_down')                 AS model_down_turns,
  count(*) FILTER (WHERE problem = 'apology')                    AS apology_turns,
  count(*) FILTER (WHERE n_signals > 0)                          AS signal_turns,
  round(100.0 * count(*) FILTER (WHERE n_signals > 0) / NULLIF(count(*), 0), 1) AS signal_rate_pct,
  count(*) FILTER (WHERE asked_form)                             AS form_turns,
  count(*) FILTER (WHERE lead_by = 'model')                      AS lead_model,
  count(*) FILTER (WHERE lead_by = 'template')                   AS lead_template,
  round(avg(latency_ms))                                         AS avg_latency_ms,
  percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)       AS p95_latency_ms,
  sum(bedrock_model_calls)                                       AS bedrock_model_calls,
  sum(guardrail_calls)                                           AS guardrail_calls,
  sum(tokens_in)                                                 AS tokens_in,
  sum(tokens_out)                                                AS tokens_out
FROM app.v_agent_turn
GROUP BY day_kst;

-- 읽기 전용 역할(로그인 없음). QuickSight 로그인 사용자는 A가 만들고 GRANT tms_report TO <사용자>로 준다(비밀번호는 저장소에 두지 않는다)
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tms_report') THEN
    CREATE ROLE tms_report NOLOGIN;
  END IF;
END
$$;
GRANT USAGE ON SCHEMA app TO tms_report;
GRANT SELECT ON app.v_agent_turn, app.v_agent_signal, app.v_agent_daily TO tms_report;
GRANT SELECT ON app.v_agent_turn, app.v_agent_signal, app.v_agent_daily TO tms_app;  -- 뷰는 004의 'ALL TABLES' GRANT 뒤에 생겨 따로 준다
-- A의 팀 운영 현황판(spec 020) 읽기 계정이 있으면 같은 뷰를 읽게 한다(Quick RDS 데이터셋으로 붙일 수 있게). 없으면(로컬·020 적용 전) 건너뛴다
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tms_ops_reader') THEN
    GRANT USAGE ON SCHEMA app TO tms_ops_reader;
    GRANT SELECT ON app.v_agent_turn, app.v_agent_signal, app.v_agent_daily TO tms_ops_reader;
  END IF;
END
$$;
