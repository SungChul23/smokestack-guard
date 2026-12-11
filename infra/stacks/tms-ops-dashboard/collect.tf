# 현황판 요약 수집 (020 research R12)
# VPC 밖 Lambda가 매일 B(수집·연기 라이브)·C·D·비용을 요약해 현황판 버킷에 한 줄 JSON으로 쓴다. 원본 버킷은 읽기만 한다(원칙 I).

resource "aws_s3_bucket" "ops" {
  bucket = var.ops_bucket_name
}

resource "aws_s3_bucket_public_access_block" "ops" {
  bucket                  = aws_s3_bucket.ops.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "ops" {
  bucket = aws_s3_bucket.ops.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "ops" {
  bucket = aws_s3_bucket.ops.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# 요약(ops/)은 지우지 않는다: 서버 로그 요약은 14일이 지나면 다시 만들 수 없다. Athena 결과만 7일 뒤 지운다.
resource "aws_s3_bucket_lifecycle_configuration" "ops" {
  bucket = aws_s3_bucket.ops.id
  rule {
    id     = "athena-results-7d"
    status = "Enabled"
    filter {
      prefix = "athena-results/"
    }
    expiration {
      days = 7
    }
  }
}

data "aws_sns_topic" "alerts" {
  name = var.alert_topic_name
}

locals {
  state_machine_arns = [for n in var.state_machine_names : "arn:aws:states:${local.region}:${local.account_id}:stateMachine:${n}"]
}

module "ops_collect" {
  source = "../../modules/scheduled-collector"

  name       = "tms-ops-collect"
  source_dir = "${path.module}/../../../services/ops-collect"
  handler    = "handler.handler"
  runtime    = "python3.12"

  # 하루치 네 가지 + Logs Insights 대기(최대 60초). 지난 기록을 여러 날 다시 만들 때도 넉넉히
  timeout_seconds = 600
  memory_mb       = 256

  environment_variables = {
    RAW_BUCKET          = var.raw_bucket_name
    OPS_BUCKET          = aws_s3_bucket.ops.bucket
    AGENT_LOG_GROUP     = var.agent_log_group
    STATE_MACHINE_ARNS  = join(",", local.state_machine_arns)
    LIVE_BUCKET         = var.live_bucket_name
    SMOKE_CAMERAS_PARAM = var.smoke_cameras_param
  }

  bucket_arn = null # 기본 버킷 권한 대신 아래 문장으로 경로를 좁힌다

  additional_policy_statements = [
    {
      sid       = "ListRawRunRecords"
      actions   = ["s3:ListBucket"]
      resources = ["arn:aws:s3:::${var.raw_bucket_name}"]
      conditions = [{
        test     = "StringLike"
        variable = "s3:prefix"
        values   = ["reports/missing_rate/*", "silver2/_runs/*"]
      }]
    },
    {
      sid     = "ReadRawRunRecords"
      actions = ["s3:GetObject"]
      resources = [
        "arn:aws:s3:::${var.raw_bucket_name}/reports/missing_rate/*",
        "arn:aws:s3:::${var.raw_bucket_name}/silver2/_runs/*",
      ]
    },
    {
      sid       = "WriteOpsSummaries"
      actions   = ["s3:PutObject"]
      resources = ["${aws_s3_bucket.ops.arn}/ops/*"]
    },
    {
      sid       = "QueryAgentActivity"
      actions   = ["logs:StartQuery"]
      resources = ["arn:aws:logs:${local.region}:${local.account_id}:log-group:${var.agent_log_group}:*"]
    },
    {
      # GetQueryResults·StopQuery는 리소스를 지정할 수 없다
      sid       = "ReadQueryResults"
      actions   = ["logs:GetQueryResults", "logs:StopQuery"]
      resources = ["*"]
    },
    {
      sid       = "ListPipelineRuns"
      actions   = ["states:ListExecutions"]
      resources = local.state_machine_arns
    },
    {
      # 실패한 실행의 오류 이름만 읽는다
      sid       = "ReadFailedRun"
      actions   = ["states:DescribeExecution"]
      resources = [for n in var.state_machine_names : "arn:aws:states:${local.region}:${local.account_id}:execution:${n}:*"]
    },
    {
      # 연기 라이브 기록(R16): run 목록·분 단위 시계열 파일 이름·경보 파일. 사진·상태·시청 신호는 읽지 않는다
      sid       = "ListSmokeLiveRecords"
      actions   = ["s3:ListBucket"]
      resources = ["arn:aws:s3:::${var.live_bucket_name}"]
      conditions = [{
        test     = "StringLike"
        variable = "s3:prefix"
        values   = ["smoke-live/*/runs/*", "smoke-live/*/events/*"]
      }]
    },
    {
      sid       = "ReadSmokeEvents"
      actions   = ["s3:GetObject"]
      resources = ["arn:aws:s3:::${var.live_bucket_name}/smoke-live/*/events/*"]
    },
    {
      sid       = "ReadSmokeCameras"
      actions   = ["ssm:GetParameter"]
      resources = ["arn:aws:ssm:${local.region}:${local.account_id}:parameter${var.smoke_cameras_param}"]
    },
    {
      # IVS 송출·시청 지표(AWS/IVS). GetMetricData는 리소스를 지정할 수 없다
      sid       = "ReadIvsMetrics"
      actions   = ["cloudwatch:GetMetricData"]
      resources = ["*"]
    },
    {
      # 비용 탐색기 API는 리소스를 지정할 수 없다. 하루 1번, 요청당 $0.01
      sid       = "ReadDailyCost"
      actions   = ["ce:GetCostAndUsage"]
      resources = ["*"]
    },
  ]

  maximum_retry_attempts = 1 # 같은 날짜는 덮어써서 다시 해도 안전하다(멱등). 비용 탐색기 요청을 아끼려 1번만

  schedule_expression = var.collect_schedule
  schedule_timezone   = "Asia/Seoul"
  schedule_input      = jsonencode({}) # 빈 입력 = KST 어제 하루

  alarm_topic_arn          = data.aws_sns_topic.alerts.arn
  alarm_period_seconds     = 86400
  alarm_treat_missing_data = "notBreaching"
  alarm_description        = "tms-ops-collect 현황판 요약 수집 실패 (020)"
}
