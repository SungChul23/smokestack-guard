# 현황판 요약 읽기: Glue tms_ops + Athena 작업 그룹 + Quick Athena 데이터 소스 (020 research R12, contracts §4-1)
# 테이블: collect_daily·pipeline_run·agent_daily·cost_daily·sfn_run + 연기 라이브 3개(R16).

resource "aws_glue_catalog_database" "ops" {
  name        = "tms_ops"
  description = "Team ops dashboard daily summaries (JSONL in s3://${var.ops_bucket_name}/ops/). Written only by tms-ops-collect (020)"
}

resource "aws_athena_workgroup" "ops" {
  name = "tms-ops"

  configuration {
    enforce_workgroup_configuration    = true
    publish_cloudwatch_metrics_enabled = false

    result_configuration {
      output_location = "s3://${aws_s3_bucket.ops.bucket}/athena-results/"
      encryption_configuration {
        encryption_option = "SSE_S3"
      }
    }
  }
}

# Quick이 Athena 데이터 소스를 읽을 때 맡는 역할 (plan 부여 권한 표)
resource "aws_iam_role" "quick_athena" {
  name               = "tms-quick-athena"
  description        = "Quick Athena data source role - read tms_ops summaries via workgroup tms-ops (020)"
  assume_role_policy = data.aws_iam_policy_document.quick_vpc_trust.json
}

data "aws_iam_policy_document" "quick_athena" {
  statement {
    sid = "RunQueries"
    actions = [
      "athena:StartQueryExecution",
      "athena:GetQueryExecution",
      "athena:GetQueryResults",
      "athena:StopQueryExecution",
      "athena:GetWorkGroup",
    ]
    resources = [aws_athena_workgroup.ops.arn]
  }

  statement {
    sid = "ReadCatalog"
    actions = [
      "glue:GetDatabase",
      "glue:GetDatabases",
      "glue:GetTable",
      "glue:GetTables",
      "glue:GetPartition",
      "glue:GetPartitions",
    ]
    resources = [
      "arn:aws:glue:${local.region}:${local.account_id}:catalog",
      aws_glue_catalog_database.ops.arn,
      "arn:aws:glue:${local.region}:${local.account_id}:table/${aws_glue_catalog_database.ops.name}/*",
    ]
  }

  statement {
    sid       = "ListOpsBucket"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.ops.arn]
  }

  statement {
    sid       = "ReadSummaries"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.ops.arn}/ops/*"]
  }

  statement {
    sid       = "WriteQueryResults"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
    resources = ["${aws_s3_bucket.ops.arn}/athena-results/*"]
  }
}

resource "aws_iam_role_policy" "quick_athena" {
  name   = "tms-quick-athena"
  role   = aws_iam_role.quick_athena.id
  policy = data.aws_iam_policy_document.quick_athena.json
}

resource "aws_quicksight_data_source" "athena" {
  count = var.data_source_enabled ? 1 : 0

  data_source_id = "tms-ops-athena"
  name           = "tms-ops-athena"
  type           = "ATHENA"

  parameters {
    athena {
      work_group = aws_athena_workgroup.ops.name
      role_arn   = aws_iam_role.quick_athena.arn
    }
  }

  permission {
    principal = local.quick_principal
    actions   = local.data_source_actions
  }

  depends_on = [aws_iam_role_policy.quick_athena]
}

# ── 요약 테이블 (data-model §8) ─────────────────────────────────────────────────────
# 한 줄 JSON(OpenX SerDe), 파티션 dt는 프로젝션으로 계산한다(크롤러·파티션 등록 없음). 날짜는 DATE, 시각은 ISO 문자열.
locals {
  ops_tables = {
    collect_daily = {
      description = "B 수집 누락률 (reports/missing_rate/ 리포트를 매일 한 줄로)"
      columns = {
        target_date         = "date", expected = "int", missing_count = "int", missing_rate = "double",
        source_outage_slots = "int", ours_expected = "int", ours_missing = "int",
        folders_in_day      = "int", inspect_fail = "int", meta_missing = "int", raw_missing = "int",
        generated_at        = "string", source_key = "string"
      }
    }
    pipeline_run = {
      description = "C Silver·ML-ready 실행과 계약 검사 (silver2/_runs/ 기록을 실행마다 한 줄로)"
      columns = {
        run_folder   = "string", kind = "string", data_source = "string", table_name = "string", result = "string",
        range_start  = "date", range_end = "date", row_count = "bigint", duplicate_keys = "int",
        n_violations = "int", mode = "string", started_at = "string", finished_at = "string",
        duration_s   = "double", source_key = "string"
      }
    }
    agent_daily = {
      description = "D 에이전트 활동 (/tms/app/agent 활동 줄을 이벤트마다 하루 한 줄로)"
      columns = {
        activity_date  = "date", event = "string", n = "int", n_blocked = "int", n_error = "int",
        latency_ms_avg = "double", latency_ms_p95 = "double"
      }
    }
    cost_daily = {
      description = "A 서비스별 일 비용, 크레딧·환불 빼기 전 (비용 탐색기)"
      columns     = { cost_date = "date", service = "string", cost_usd = "double" }
    }
    sfn_run = {
      description = "A 상태 머신 실행 (추론·Silver·RDS 적재, 실행마다 한 줄, 실패면 오류 이름)"
      columns = {
        run_date   = "date", state_machine = "string", execution_name = "string", status = "string",
        started_at = "string", stopped_at = "string", duration_s = "double", error = "string"
      }
    }
    smoke_live_daily = {
      description = "B 연기 라이브 카메라별 하루 (분석한 분·경보 수·송출/시청 초, 송출 효율 재료) R16"
      columns = {
        live_date        = "date", camera = "string", camera_name = "string", analysis_minutes = "int", runs = "int",
        events_confirmed = "int", max_area = "double", broadcast_s = "double", watched_broadcast_s = "double",
        delivered_s      = "double", peak_views = "int"
      }
    }
    smoke_event = {
      description = "B 연기 라이브 경보 (그날 KST 확정, 경보마다 한 줄, 사진 경로 없음) R16"
      columns = {
        event_date      = "date", camera = "string", event_id = "string", run_id = "string", state = "string",
        start_at        = "timestamp", confirmed_at = "timestamp", end_at = "timestamp", duration_s = "double",
        area_at_confirm = "double", max_area = "double", mean_area = "double", ended_by = "string", has_snapshot = "int"
      }
    }
    smoke_viewers_5m = {
      description = "B 연기 라이브 5분 칸 (IVS 동시 시청 최대·평균, 송출·시청 초, 사람별 기록 없음) R16"
      columns = {
        view_date = "date", camera = "string", bucket_at = "timestamp", views_max = "int", views_avg = "double",
        input_s   = "double", delivered_s = "double"
      }
    }
  }
}

resource "aws_glue_catalog_table" "ops" {
  for_each = local.ops_tables

  name          = each.key
  database_name = aws_glue_catalog_database.ops.name
  description   = each.value.description
  table_type    = "EXTERNAL_TABLE"

  parameters = {
    "classification"              = "json"
    "projection.enabled"          = "true"
    "projection.dt.type"          = "date"
    "projection.dt.format"        = "yyyy-MM-dd"
    "projection.dt.range"         = "2026-11-01,NOW"
    "projection.dt.interval"      = "1"
    "projection.dt.interval.unit" = "DAYS"
    "storage.location.template"   = "s3://${aws_s3_bucket.ops.bucket}/ops/${each.key}/dt=$${dt}/"
  }

  partition_keys {
    name = "dt"
    type = "string"
  }

  storage_descriptor {
    location      = "s3://${aws_s3_bucket.ops.bucket}/ops/${each.key}/"
    input_format  = "org.apache.hadoop.mapred.TextInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat"

    ser_de_info {
      serialization_library = "org.openx.data.jsonserde.JsonSerDe"
      parameters            = { "ignore.malformed.json" = "false" }
    }

    dynamic "columns" {
      for_each = each.value.columns
      content {
        name = columns.key
        type = columns.value
      }
    }
  }
}
