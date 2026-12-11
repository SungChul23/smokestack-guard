# 연기 라이브 경고 메일 (B spec 106, A 인프라 #149)
#
# 작업자(로컬 PC)가 경고 조건(지속 10초 이상 + 최대 면적 1% 이상, 카메라별 10분 쿨다운)을 넘으면
# smoke-live/<camera>/alerts/<event_file>.json을 한 번 쓴다. 그 뒤는 모두 AWS가 한다:
#
#   S3 알림(카메라마다 alerts/ + .json) → SQS 대기열 → Lambda tms-smoke-live-alert
#     → 중복 확인(alerts-sent/) → 경고 사진 1시간 링크 → SNS 토픽 tms-smoke-live-alerts → 이메일
#
# - 대기열을 두는 이유: Lambda가 실패하면 메시지가 돌아와 3번 다시 시도하고, 그래도 실패하면 DLQ에 남는다.
#   DLQ에 하나라도 있거나 Lambda 오류가 나면 운영 토픽(tms-collector-alerts)으로 알린다. 경고를 잃지 않는다.
# - 대기열 암호화는 SSE-SQS다. KMS 기본 키(aws/sqs)로 하면 S3가 대기열에 보내지 못한다.
# - S3 알림 설정은 버킷당 하나뿐이다(aws_s3_bucket_notification). 이 버킷에 다른 알림을 더하려면 이 리소스에 넣는다.
# - 받는 사람 주소는 TF_VAR_smoke_alert_email로만 넘긴다. 비어 있으면 구독을 만들지 않는다(다른 일로 apply할 때 안전).
# - 지우기 권한은 누구에게도 없다. 시험 기록 정리는 사람이 한다.

locals {
  alert_name = "tms-smoke-live-alert"
  alert_src  = "${path.module}/../../../services/smoke-live-alert"

  alert_read_arns = [for d in ["alerts", "alerts-sent", "snapshots"] : "${aws_s3_bucket.live.arn}/${local.prefix}*/${d}/*"]
  alert_sent_arns = ["${aws_s3_bucket.live.arn}/${local.prefix}*/alerts-sent/*"]

  # Lambda 제한 30초 × 6 (AWS 권장: 대기열 가시성 제한 ≥ 함수 제한 × 6)
  alert_timeout_s = 30
}

data "aws_sns_topic" "ops_alerts" {
  name = var.ops_alert_topic_name
}

# ---------------------------------------------------------------------------
# 메일: SNS 토픽 + 이메일 구독 (구독 확인 메일은 받는 사람이 직접 누른다)
# ---------------------------------------------------------------------------

resource "aws_sns_topic" "smoke_alerts" {
  name = "tms-smoke-live-alerts"
}

resource "aws_sns_topic_subscription" "smoke_alert_email" {
  count     = var.smoke_alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.smoke_alerts.arn
  protocol  = "email"
  endpoint  = var.smoke_alert_email
}

# ---------------------------------------------------------------------------
# 대기열: 경고 대기열 + 실패분 보관함(DLQ)
# ---------------------------------------------------------------------------

resource "aws_sqs_queue" "alert_dlq" {
  name                      = "${local.alert_name}-dlq"
  message_retention_seconds = 1209600 # 14일
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "alert" {
  name                       = local.alert_name
  visibility_timeout_seconds = local.alert_timeout_s * 6
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.alert_dlq.arn
    maxReceiveCount     = 3
  })
}

# 이 버킷의 S3 알림만 대기열에 넣을 수 있다
data "aws_iam_policy_document" "alert_queue" {
  statement {
    sid       = "FromLiveBucket"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.alert.arn]

    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_s3_bucket.live.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_sqs_queue_policy" "alert" {
  queue_url = aws_sqs_queue.alert.id
  policy    = data.aws_iam_policy_document.alert_queue.json
}

# 카메라마다 smoke-live/<camera>/alerts/*.json이 생기면 대기열로.
# 필터는 앞부분(prefix)만 되고 와일드카드가 안 돼 카메라마다 둔다(수명 주기와 같은 이유).
resource "aws_s3_bucket_notification" "live" {
  bucket = aws_s3_bucket.live.id

  dynamic "queue" {
    for_each = local.cameras
    content {
      id            = "alert-${queue.key}"
      queue_arn     = aws_sqs_queue.alert.arn
      events        = ["s3:ObjectCreated:*"]
      filter_prefix = "${queue.value.prefix}alerts/"
      filter_suffix = ".json"
    }
  }

  # S3는 알림을 만들 때 대기열 정책이 자기를 허용하는지 먼저 검사한다
  depends_on = [aws_sqs_queue_policy.alert]
}

# ---------------------------------------------------------------------------
# 메일 Lambda (B 코드: services/smoke-live-alert, 표준 라이브러리 + boto3)
# ---------------------------------------------------------------------------

data "archive_file" "alert" {
  type             = "zip"
  output_path      = "${local.alert_src}/build/${local.alert_name}.zip"
  output_file_mode = "0666"

  source {
    content  = file("${local.alert_src}/lambda_handler.py")
    filename = "lambda_handler.py"
  }

  source {
    content  = file("${local.alert_src}/alert_mail.py")
    filename = "alert_mail.py"
  }
}

resource "aws_cloudwatch_log_group" "alert" {
  name              = "/aws/lambda/${local.alert_name}"
  retention_in_days = 14
}

data "aws_iam_policy_document" "alert_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "alert" {
  name               = local.alert_name
  description        = "Smoke live alert mail Lambda (spec 106)" # IAM 설명은 영문만 된다
  assume_role_policy = data.aws_iam_policy_document.alert_assume.json
}

data "aws_iam_policy_document" "alert" {
  # 경고 기록 읽기, 보낸 표시 확인, 경고 사진 확인·서명 URL
  statement {
    sid       = "ReadAlertsAndPhotos"
    actions   = ["s3:GetObject"]
    resources = local.alert_read_arns
  }

  # 보낸 표시(중복 메일 막기). 덮어쓰기·지우기 없음
  statement {
    sid       = "MarkSent"
    actions   = ["s3:PutObject"]
    resources = local.alert_sent_arns
  }

  # 보낸 표시가 없을 때 403 대신 404를 받으려면 목록 권한이 필요하다(그 접두어만)
  statement {
    sid       = "ListSentMarks"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.live.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["${local.prefix}*/alerts-sent/*"]
    }
  }

  statement {
    sid       = "SendMail"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.smoke_alerts.arn]
  }

  statement {
    sid       = "ReadQueue"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [aws_sqs_queue.alert.arn]
  }

  statement {
    sid       = "OwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.alert.arn}:*"]
  }
}

resource "aws_iam_role_policy" "alert" {
  name   = local.alert_name
  role   = aws_iam_role.alert.id
  policy = data.aws_iam_policy_document.alert.json
}

resource "aws_lambda_function" "alert" {
  function_name    = local.alert_name
  description      = "Smoke live alert record -> alert mail (spec 106)"
  role             = aws_iam_role.alert.arn
  runtime          = "python3.12"
  handler          = "lambda_handler.handler"
  filename         = data.archive_file.alert.output_path
  source_code_hash = data.archive_file.alert.output_base64sha256
  memory_size      = 128
  timeout          = local.alert_timeout_s

  environment {
    variables = {
      BUCKET            = aws_s3_bucket.live.id
      TOPIC_ARN         = aws_sns_topic.smoke_alerts.arn
      DASHBOARD_URL     = var.smoke_alert_dashboard_url
      PHOTO_URL_SECONDS = "3600"
    }
  }

  depends_on = [aws_cloudwatch_log_group.alert, aws_iam_role_policy.alert]
}

# 한 번에 하나씩, 최대 동시 2 (예약 동시 실행은 쓰지 않는다)
resource "aws_lambda_event_source_mapping" "alert" {
  event_source_arn = aws_sqs_queue.alert.arn
  function_name    = aws_lambda_function.alert.arn
  batch_size       = 1

  scaling_config {
    maximum_concurrency = 2
  }
}

# ---------------------------------------------------------------------------
# 알람 → 운영 토픽 (경고 메일 토픽과 따로)
# ---------------------------------------------------------------------------

resource "aws_cloudwatch_metric_alarm" "alert_dlq" {
  alarm_name          = "${local.alert_name}-dlq-not-empty"
  alarm_description   = "연기 경고 메일이 3번 재시도 뒤에도 실패해 DLQ에 남았다. 재처리: services/smoke-live-alert/README.md"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = aws_sqs_queue.alert_dlq.name
  }

  alarm_actions = [data.aws_sns_topic.ops_alerts.arn]
  ok_actions    = [data.aws_sns_topic.ops_alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "alert_errors" {
  alarm_name          = "${local.alert_name}-errors"
  alarm_description   = "연기 경고 메일 Lambda 오류(대기열이 다시 시도한다). 로그: /aws/lambda/${local.alert_name}"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = aws_lambda_function.alert.function_name
  }

  alarm_actions = [data.aws_sns_topic.ops_alerts.arn]
  ok_actions    = [data.aws_sns_topic.ops_alerts.arn]
}
