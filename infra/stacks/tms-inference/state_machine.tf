# 상태 머신·예약·알림 (spec 019 plan "상태 머신 흐름", data-model §6).
# RDS 존재 확인·SNS 발행·상태 파일 기록은 VPC 밖에서 해야 하므로 상태 머신이 맡는다(012와 같음).
# 단계 사이에는 S3 경로와 요약만 넘긴다(256KB 제한, FR-003).

locals {
  db_arn = "arn:aws:rds:${local.region}:${local.account_id}:db:${var.db_instance_identifier}"

  lambda_retry = [{
    ErrorEquals     = ["Lambda.TooManyRequestsException", "Lambda.ServiceException", "Lambda.SdkClientException", "Lambda.AWSLambdaException"]
    IntervalSeconds = 20
    MaxAttempts     = 2
    BackoffRate     = 2
  }]
  to_failure = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.error", Next = "NotifyFailure" }]

  definition = {
    Comment        = "Inference pipeline skeleton (spec 019)"
    StartAt        = "Precheck"
    TimeoutSeconds = 900
    States = {
      Precheck = {
        Type           = "Task"
        Resource       = "arn:aws:states:::lambda:invoke"
        Parameters     = { FunctionName = aws_lambda_function.fn["precheck"].arn, "Payload.$" = "$" }
        ResultSelector = { "Payload.$" = "$.Payload" }
        ResultPath     = "$.precheck"
        Retry          = local.lambda_retry
        Catch          = local.to_failure
        Next           = "HasNew"
      }
      HasNew = {
        Type    = "Choice"
        Choices = [{ Variable = "$.precheck.Payload.has_new", BooleanEquals = true, Next = "Features" }]
        Default = "NoNewData"
      }
      NoNewData = { Type = "Succeed" }

      Features = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.fn["features"].arn
          Payload      = { "execution.$" = "$$.Execution.Name" }
        }
        ResultSelector = { "Payload.$" = "$.Payload" }
        ResultPath     = "$.features"
        Retry          = local.lambda_retry
        Catch          = local.to_failure
        Next           = "HasTargets"
      }
      HasTargets = {
        Type    = "Choice"
        Choices = [{ Variable = "$.features.Payload.n_targets", NumericGreaterThan = 0, Next = "Invoke" }]
        Default = "BuildCommit"
      }

      Invoke = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.fn["invoke"].arn
          Payload = {
            "run_id.$"       = "$.features.Payload.run_id"
            "features_uri.$" = "$.features.Payload.features_uri"
          }
        }
        ResultSelector = { "Payload.$" = "$.Payload" }
        ResultPath     = "$.invoke"
        Retry          = local.lambda_retry
        Catch          = local.to_failure
        Next           = "Decide"
      }

      Decide = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.fn["decide"].arn
          Payload = {
            "run_id.$"       = "$.features.Payload.run_id"
            "features_uri.$" = "$.features.Payload.features_uri"
            "slots.$"        = "$.invoke.Payload.slots"
          }
        }
        ResultSelector = { "Payload.$" = "$.Payload" }
        ResultPath     = "$.decide"
        Retry          = local.lambda_retry
        Catch          = local.to_failure
        Next           = "CheckDb"
      }

      CheckDb = {
        Type           = "Task"
        Resource       = "arn:aws:states:::aws-sdk:rds:describeDBInstances"
        Parameters     = { DbInstanceIdentifier = var.db_instance_identifier }
        ResultSelector = { "inst.$" = "$.DbInstances[0]" }
        ResultPath     = "$.db"
        Catch = [
          { ErrorEquals = ["Rds.DbInstanceNotFoundException", "Rds.DbInstanceNotFoundFault"], ResultPath = null, Next = "BuildCommit" },
          { ErrorEquals = ["States.ALL"], ResultPath = "$.error", Next = "NotifyFailure" },
        ]
        Next = "IsAvailable"
      }
      IsAvailable = {
        Type    = "Choice"
        Choices = [{ Variable = "$.db.inst.DbInstanceStatus", StringEquals = "available", Next = "Save" }]
        Default = "BuildCommit" # RDS가 꺼져 있어도 판정은 gold/decisions/에 남는다(FR-025)
      }

      Save = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.fn["save"].arn
          Payload = {
            "run_id.$"            = "$.features.Payload.run_id"
            "decisions_uri.$"     = "$.decide.Payload.decisions_uri"
            "started_at.$"        = "$$.Execution.StartTime"
            "source_changed_at.$" = "$.precheck.Payload.source_changed_at"
            "features.$"          = "$.features.Payload"
            "invoke.$"            = "$.invoke.Payload"
            "decide.$"            = "$.decide.Payload"
            "db_host.$"           = "$.db.inst.Endpoint.Address"
            "db_port.$"           = "$.db.inst.Endpoint.Port"
          }
        }
        ResultSelector = { "Payload.$" = "$.Payload" }
        ResultPath     = "$.save"
        Retry          = local.lambda_retry
        Catch          = local.to_failure
        Next           = "NeedNotify"
      }
      NeedNotify = {
        Type    = "Choice"
        Choices = [{ Variable = "$.save.Payload.changed[0]", IsPresent = true, Next = "NotifyStage" }]
        Default = "BuildCommit"
      }
      NotifyStage = {
        Type     = "Task"
        Resource = "arn:aws:states:::sns:publish"
        Parameters = {
          TopicArn    = aws_sns_topic.stage.arn
          Subject     = "[tms] 경고 단계 상승"
          "Message.$" = "States.Format('기준 시각 {} 판정에서 단계가 오른 굴뚝·항목입니다 (실행 {}).\n\n{}', $.features.Payload.as_of, $.features.Payload.run_id, States.JsonToString($.save.Payload.changed))"
        }
        ResultPath = null
        Catch      = local.to_failure
        Next       = "BuildCommit"
      }

      # 마지막 성공 기록 — 실패한 실행은 상태를 바꾸지 않으므로 다음 예약이 다시 시도한다(research R2)
      BuildCommit = {
        Type = "Pass"
        Parameters = {
          "source_changed_at.$" = "$.precheck.Payload.source_changed_at"
          "as_of.$"             = "$.features.Payload.as_of"
          "run_id.$"            = "$.features.Payload.run_id"
          "execution.$"         = "$$.Execution.Name"
        }
        ResultPath = "$.commit"
        Next       = "Commit"
      }
      Commit = {
        Type     = "Task"
        Resource = "arn:aws:states:::aws-sdk:s3:putObject"
        Parameters = {
          Bucket      = aws_s3_bucket.results.bucket
          Key         = "state/latest.json"
          ContentType = "application/json"
          "Body.$"    = "States.JsonToString($.commit)"
        }
        ResultPath = null
        Catch      = local.to_failure
        Next       = "Done"
      }
      Done = { Type = "Succeed" }

      NotifyFailure = {
        Type     = "Task"
        Resource = "arn:aws:states:::sns:publish"
        Parameters = {
          TopicArn    = data.aws_sns_topic.alerts.arn
          Subject     = "[tms] inference failed"
          "Message.$" = "States.Format('실행 {} 실패\n입력 {}\n오류 {}\n원인 {}', $$.Execution.Name, States.JsonToString($$.Execution.Input), $.error.Error, $.error.Cause)"
        }
        ResultPath = null
        Next       = "Failed"
      }
      Failed = { Type = "Fail", Error = "InferenceFailed" }
    }
  }
}

# ── 단계 변경 알림 토픽 (운영 실패 알림과 따로, spec Assumptions) ──
resource "aws_sns_topic" "stage" {
  name = "${local.name}-stage"
}

resource "aws_sns_topic_subscription" "stage_email" {
  topic_arn = aws_sns_topic.stage.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# ── 상태 머신 ──
data "aws_iam_policy_document" "sfn_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "sfn" {
  name               = "tms-sfn-inference"
  assume_role_policy = data.aws_iam_policy_document.sfn_assume.json
}

data "aws_iam_policy_document" "sfn" {
  statement {
    sid       = "InvokeSteps"
    actions   = ["lambda:InvokeFunction"]
    resources = flatten([for f in aws_lambda_function.fn : [f.arn, "${f.arn}:*"]])
  }
  statement {
    sid       = "DescribeDb"
    actions   = ["rds:DescribeDBInstances"]
    resources = [local.db_arn]
  }
  statement {
    sid       = "WriteState"
    actions   = ["s3:PutObject"]
    resources = [local.state_object]
  }
  statement {
    sid       = "Notify"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.stage.arn, data.aws_sns_topic.alerts.arn]
  }
}

resource "aws_iam_role_policy" "sfn" {
  name   = "tms-sfn-inference"
  role   = aws_iam_role.sfn.id
  policy = data.aws_iam_policy_document.sfn.json
}

resource "aws_sfn_state_machine" "inference" {
  name       = local.name
  role_arn   = aws_iam_role.sfn.arn
  type       = "STANDARD"
  definition = jsonencode(local.definition)
}

# 시간 초과·중단은 NotifyFailure를 거치지 않으므로 알람으로 잡는다 (실패는 NotifyFailure가 메일)
resource "aws_cloudwatch_metric_alarm" "timed_out" {
  alarm_name          = "${local.name}-timed-out"
  alarm_description   = "추론 상태 머신 시간 초과(15분). 피처·호출 단계가 막혔는지 로그 검색에서 확인 (spec 019)"
  namespace           = "AWS/States"
  metric_name         = "ExecutionsTimedOut"
  dimensions          = { StateMachineArn = aws_sfn_state_machine.inference.arn }
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [data.aws_sns_topic.alerts.arn]
}

# ── 예약 (처음 꺼짐, FR-001) ──
data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "tms-scheduler-inference"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["states:StartExecution"]
    resources = [aws_sfn_state_machine.inference.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "tms-scheduler-inference"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "inference" {
  name                         = local.name
  schedule_expression          = "cron(20,50 * * * ? *)" # 새 폴더(:10·:40)와 대시보드 적재(:15·:45) 뒤
  schedule_expression_timezone = "Asia/Seoul"
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_sfn_state_machine.inference.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ force = false })
  }
}
