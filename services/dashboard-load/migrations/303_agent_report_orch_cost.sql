-- 303: 에이전트 보고 뷰에 오케스트레이션·비용·답 칸 추가 (spec 326, D 작성 2026-12-04). D 대역(301~400). 302 다음에 적용된다(이름순)
-- QuickSight(또는 A의 현황판)에서 질문마다 '어느 분야 Agent가 처리했나·비용이 얼마인가·무엇이라 답했나'를 보게 한다.
-- 뷰만 바꾼다(표 변경 없음). CREATE OR REPLACE라 몇 번 실행해도 안전하고, 302의 권한(tms_report·tms_app·tms_ops_reader)은 그대로 남는다.
-- 새 칸은 맨 뒤에만 붙인다(PostgreSQL은 기존 칸의 이름·순서·형식을 바꾸는 OR REPLACE를 거부한다).
-- 비용 단가는 추정(Haiku 4.5: 입력 $1, 출력 $5, 캐시 읽기 $0.1 / 백만 토큰). 실제 청구는 Cost Explorer.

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
  q.question_masked,
  -- 303 추가(맨 뒤에만 붙인다: CREATE OR REPLACE VIEW는 기존 칸 순서를 바꿀 수 없다)
  a.evidence->'orch'->>'by'                                     AS orch_by,         -- code | model | fallback | follow | fixed (단일 경로면 NULL)
  (SELECT string_agg(d, '+') FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(a.evidence->'orch'->'domains') = 'array' THEN a.evidence->'orch'->'domains' ELSE '[]'::jsonb END) d) AS orch_domains,  -- data | decision | law | general | video | fixed
  (a.evidence->'orch'->>'passed')::boolean                       AS orch_passed,     -- 분야 Agent가 넘겨 일반 Agent가 처리했나
  round(((COALESCE((q.tokens->>'in')::numeric, 0) * 1.00 + COALESCE((q.tokens->>'out')::numeric, 0) * 5.00
          + COALESCE((q.tokens->>'cache_read')::numeric, 0) * 0.10) / 1000000), 6) AS cost_usd_est,  -- Haiku 4.5 단가 추정(app/pricing.py와 같음)
  left(a.body_masked, 500)                                      AS answer_masked    -- 답(가린 글) 앞 500자
FROM app.message a
LEFT JOIN app.message u ON u.conversation_id = a.conversation_id AND u.seq = a.seq - 1 AND u.role = 'user'
LEFT JOIN app.query_log q ON q.request_id = a.evidence->>'request_id'
WHERE a.role = 'assistant';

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
  sum(tokens_out)                                                AS tokens_out,
  -- 303 추가
  sum(cost_usd_est)                                              AS cost_usd_est,
  count(*) FILTER (WHERE orch_by = 'fallback')                   AS orch_fallback_turns,
  count(*) FILTER (WHERE orch_passed)                            AS orch_passed_turns
FROM app.v_agent_turn
GROUP BY day_kst;
