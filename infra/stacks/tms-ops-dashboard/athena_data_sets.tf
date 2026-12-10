# Quick 데이터셋: Athena 요약 테이블 (수집·계약·에이전트·비용·연기 라이브 탭, contracts/ops-datasets.md §4-1)
# 수집 Lambda가 매일 10:00 KST에 쓰므로 SPICE로 매일 11:00 KST 전체 갱신한다(작아서 전체로 충분).

locals {
  quick_type = {
    date = "DATETIME", timestamp = "DATETIME", string = "STRING", int = "INTEGER", bigint = "INTEGER", double = "DECIMAL"
  }
  athena_data_sets = {
    "ops-collect"  = "collect_daily"
    "ops-pipeline" = "pipeline_run"
    "ops-agent"    = "agent_daily"
    "ops-cost"     = "cost_daily"
    "ops-sfn"      = "sfn_run"
    "ops-smoke"    = "smoke_live_daily"
    "ops-smoke-ev" = "smoke_event"
    "ops-smoke-5m" = "smoke_viewers_5m"
  }
}

resource "aws_quicksight_data_set" "athena" {
  for_each = var.data_source_enabled ? local.athena_data_sets : {}

  data_set_id = each.key
  name        = each.key
  import_mode = "SPICE"

  physical_table_map {
    physical_table_map_id = each.key # Quick은 영문·숫자·하이픈만 받는다(밑줄 불가)
    relational_table {
      data_source_arn = aws_quicksight_data_source.athena[0].arn
      catalog         = "AwsDataCatalog"
      schema          = aws_glue_catalog_database.ops.name
      name            = aws_glue_catalog_table.ops[each.value].name
      dynamic "input_columns" {
        for_each = merge(local.ops_tables[each.value].columns, { dt = "string" })
        content {
          name = input_columns.key
          type = local.quick_type[input_columns.value]
        }
      }
    }
  }

  permissions {
    principal = local.quick_principal
    actions   = local.data_set_actions
  }
}

resource "aws_quicksight_refresh_schedule" "athena" {
  for_each = aws_quicksight_data_set.athena

  data_set_id = each.value.data_set_id
  schedule_id = "${each.key}-daily"

  schedule {
    refresh_type = "FULL_REFRESH"
    schedule_frequency {
      interval        = "DAILY"
      time_of_the_day = "11:00"
      timezone        = "Asia/Seoul"
    }
  }
}
