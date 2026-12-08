# Quick 데이터셋: RDS 뷰 5개 (모델·플랫폼 탭, contracts/ops-datasets.md §2·§3)
# SPICE로 가져오고 30분마다 증분 갱신한다(되돌아보기 2일, research R6). 처음 만들 때 전체 가져오기가 한 번 돈다.
# 칸 형식은 계약 §3과 같다. 뷰 칸을 바꾸면 이 표와 계약을 같이 고친다.

locals {
  # ml 스키마가 아닌 RDS 데이터셋 (에이전트 기록은 app 스키마)
  rds_schema = { "ops-agent-turn" = "app", "ops-agent-signal" = "app", "ops-agent-daily" = "app" }

  # 칸은 뷰의 칸 순서 그대로 적는다(Quick이 그 순서로 저장한다). 맵으로 적으면 이름순으로 바뀌어 plan마다 변경이 나온다.
  rds_data_sets = {
    "ops-model-score" = {
      view     = "v_ops_model_score"
      time_col = "measured_at"
      columns = [
        ["measured_at", "DATETIME"], ["measured_date", "DATETIME"], ["item", "STRING"], ["slot", "STRING"],
        ["model_id", "STRING"], ["threshold", "DECIMAL"], ["n_pred", "INTEGER"], ["tp", "INTEGER"],
        ["tn", "INTEGER"], ["fp", "INTEGER"], ["fn", "INTEGER"], ["unscored", "INTEGER"], ["reg_n", "INTEGER"],
        ["reg_abs_err_sum", "DECIMAL"],
        # 013 회귀 채점 (2026-12-04)
        ["reg_sq_err_sum", "DECIMAL"], ["reg_err_sum", "DECIMAL"], ["reg_naive_abs_err_sum", "DECIMAL"],
        ["reg_entry_tp", "INTEGER"], ["reg_entry_fp", "INTEGER"], ["reg_entry_fn", "INTEGER"], ["reg_entry_tn", "INTEGER"],
        # 014 회귀 진입 보조 지표(분류 라벨 기준, 2026-12-07). 마이그레이션 014를 먼저 적용해야 한다
        ["reg_lbl_tp", "INTEGER"], ["reg_lbl_fp", "INTEGER"], ["reg_lbl_fn", "INTEGER"], ["reg_lbl_tn", "INTEGER"],
      ]
    }
    "ops-coverage" = {
      view     = "v_ops_coverage"
      time_col = "measured_at"
      columns = [
        ["measured_at", "DATETIME"], ["measured_date", "DATETIME"], ["item", "STRING"], ["reason", "STRING"],
        ["n_entered", "INTEGER"], ["n_caught", "INTEGER"],
      ]
    }
    "ops-cases" = {
      view     = "v_ops_cases"
      time_col = "measured_at"
      columns = [
        ["measured_at", "DATETIME"], ["measured_date", "DATETIME"], ["item", "STRING"], ["case_type", "STRING"],
        ["stack_key", "STRING"], ["region", "STRING"], ["facility", "STRING"], ["stack_no", "STRING"],
        ["model_id", "STRING"], ["slot", "STRING"], ["stage", "STRING"], ["rule", "STRING"],
        ["ratio_pct", "DECIMAL"], ["entry_prob_60m", "DECIMAL"], ["actual_ratio_30m", "DECIMAL"],
        ["actual_ratio_60m", "DECIMAL"],
      ]
    }
    "ops-stage" = {
      view     = "v_ops_stage"
      time_col = "measured_at"
      columns = [
        ["measured_at", "DATETIME"], ["measured_date", "DATETIME"], ["item", "STRING"], ["stage", "STRING"],
        ["n", "INTEGER"],
      ]
    }
    # 에이전트 기록(D, 마이그레이션 302·303, app 스키마). 질문·답은 가린 글 앞 500자(사용자 결정 2026-12-04: 현황판에 보임)
    "ops-agent-turn" = {
      view     = "v_agent_turn"
      time_col = "answered_at_kst"
      columns = [
        ["conversation_id", "STRING"], ["answer_seq", "INTEGER"], ["turn_no", "INTEGER"],
        ["answered_at_kst", "DATETIME"], ["day_kst", "DATETIME"], ["user_sub_hash", "STRING"], ["request_id", "STRING"],
        ["route", "STRING"], ["source", "STRING"], ["status", "STRING"], ["tool", "STRING"], ["result_status", "STRING"],
        ["n_results", "INTEGER"], ["lead_by", "STRING"], ["asked_form", "BOOLEAN"], ["asked_pick", "BOOLEAN"],
        ["n_signals", "INTEGER"], ["signal_kinds", "STRING"], ["problem", "STRING"], ["latency_ms", "DECIMAL"],
        ["tokens_in", "DECIMAL"], ["tokens_out", "DECIMAL"], ["tokens_cache_read", "DECIMAL"],
        ["bedrock_model_calls", "INTEGER"], ["guardrail_calls", "INTEGER"], ["model_error", "STRING"],
        ["question_masked", "STRING"], ["orch_by", "STRING"], ["orch_domains", "STRING"], ["orch_passed", "BOOLEAN"],
        ["cost_usd_est", "DECIMAL"], ["answer_masked", "STRING"],
      ]
    }
    "ops-agent-signal" = {
      view     = "v_agent_signal"
      time_col = "day_kst"
      columns = [
        ["conversation_id", "STRING"], ["answer_seq", "INTEGER"], ["day_kst", "DATETIME"], ["user_sub_hash", "STRING"],
        ["route", "STRING"], ["tool", "STRING"], ["status", "STRING"], ["kind", "STRING"], ["from_tool", "STRING"],
        ["to_tool", "STRING"], ["asked", "STRING"], ["at_kst", "DATETIME"], ["question_masked", "STRING"],
      ]
    }
    "ops-agent-daily" = {
      view     = "v_agent_daily"
      time_col = "day_kst"
      columns = [
        ["day_kst", "DATETIME"], ["turns", "INTEGER"], ["users", "INTEGER"], ["conversations", "INTEGER"],
        ["ask_turns", "INTEGER"], ["card_turns", "INTEGER"], ["blocked_turns", "INTEGER"], ["model_down_turns", "INTEGER"],
        ["apology_turns", "INTEGER"], ["signal_turns", "INTEGER"], ["signal_rate_pct", "DECIMAL"], ["form_turns", "INTEGER"],
        ["lead_model", "INTEGER"], ["lead_template", "INTEGER"], ["avg_latency_ms", "DECIMAL"], ["p95_latency_ms", "DECIMAL"],
        ["bedrock_model_calls", "INTEGER"], ["guardrail_calls", "INTEGER"], ["tokens_in", "DECIMAL"], ["tokens_out", "DECIMAL"],
        ["cost_usd_est", "DECIMAL"], ["orch_fallback_turns", "INTEGER"], ["orch_passed_turns", "INTEGER"],
      ]
    }
    "ops-run" = {
      view     = "v_ops_run"
      time_col = "as_of"
      columns = [
        ["run_id", "STRING"], ["as_of", "DATETIME"], ["run_date", "DATETIME"], ["started_at", "DATETIME"],
        ["finished_at", "DATETIME"], ["duration_s", "DECIMAL"], ["invoke_ms", "INTEGER"], ["n_slots_ok", "INTEGER"],
        ["n_targets", "INTEGER"], ["n_eligible", "INTEGER"], ["n_hold", "INTEGER"], ["result", "STRING"],
        ["rules_version", "STRING"],
      ]
    }
  }
}

resource "aws_quicksight_data_set" "rds" {
  for_each = var.data_source_enabled ? local.rds_data_sets : {}

  data_set_id = each.key
  name        = each.key
  import_mode = "SPICE"

  physical_table_map {
    physical_table_map_id = each.key # Quick은 영문·숫자·하이픈만 받는다(밑줄 불가)
    relational_table {
      data_source_arn = aws_quicksight_data_source.rds[0].arn
      schema          = lookup(local.rds_schema, each.key, "ml")
      name            = each.value.view
      dynamic "input_columns" {
        for_each = each.value.columns
        content {
          name = input_columns.value[0]
          type = input_columns.value[1]
        }
      }
    }
  }

  refresh_properties {
    refresh_configuration {
      incremental_refresh {
        lookback_window {
          column_name = each.value.time_col
          size        = var.lookback_days
          size_unit   = "DAY"
        }
      }
    }
  }

  permissions {
    principal = local.quick_principal
    actions   = local.data_set_actions
  }
}

resource "aws_quicksight_refresh_schedule" "rds" {
  for_each = aws_quicksight_data_set.rds

  data_set_id = each.value.data_set_id
  schedule_id = "${each.key}-incremental"

  schedule {
    refresh_type = "INCREMENTAL_REFRESH"
    # 추론(:20·:50 시작, 3분 안팎)이 RDS에 저장한 뒤 가져오도록 :26·:56에 맞춘다.
    # 처음에는 만든 시각 기준(:21·:51)이라 매번 저장 1~2분 전에 돌아 한 회차씩 늦게 보였다(2026-12-02)
    start_after_date_time = "2026-12-02T09:26:00" # UTC로 저장된다(= KST 18:26). 분(:26)만 의미 있다
    schedule_frequency {
      interval = var.refresh_interval
      timezone = "Asia/Seoul"
    }
  }
}
