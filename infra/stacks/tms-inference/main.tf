# 추론 파이프라인 틀 (spec 019). Lambda 5개: 확인·피처·호출·판정은 VPC 밖, 저장만 VPC(RDS IAM 인증).
# 결과 버킷은 storage.tf, 상태 머신·예약·SNS는 state_machine.tf, SageMaker 슬롯은 sagemaker.tf (research R3·R4·R12).

data "aws_caller_identity" "current" {}

data "aws_s3_bucket" "raw" {
  bucket = var.raw_bucket_name
}

data "aws_sns_topic" "alerts" {
  name = var.alert_topic_name
}

data "aws_vpc" "main" {
  tags = { Name = "tms-vpc" }
}

data "aws_subnet" "app" {
  for_each = toset(["app-a", "app-c"])

  vpc_id = data.aws_vpc.main.id
  tags   = { Name = "tms-${each.key}" }
}

# 012 적재 Lambda와 같은 보안그룹(RDS 5432 허용)
data "aws_security_group" "loader" {
  vpc_id = data.aws_vpc.main.id
  name   = "tms-loader"
}

# C의 규칙 패키지(tms-silver가 올린 최신, PR #61 포함)와 pg8000(tms-dashboard-load가 올린 최신)
data "aws_lambda_layer_version" "rules" {
  layer_name = var.rules_layer_name
}

data "aws_lambda_layer_version" "pg8000" {
  layer_name = var.pg8000_layer_name
}

locals {
  name        = "tms-inference"
  service_dir = "${path.module}/../../../services/tms-inference"
  load_dir    = "${path.module}/../../../services/dashboard-load"
  silver_dir  = "${path.module}/../../../services/tms-silver"
  account_id  = data.aws_caller_identity.current.account_id
  region      = "ap-northeast-2"

  raw_arn     = data.aws_s3_bucket.raw.arn
  results_arn = aws_s3_bucket.results.arn
  gold_arn = {
    features    = "${aws_s3_bucket.results.arn}/gold/features/*"
    predictions = "${aws_s3_bucket.results.arn}/gold/predictions/*"
    decisions   = "${aws_s3_bucket.results.arn}/gold/decisions/*"
  }
  state_object = "${aws_s3_bucket.results.arn}/state/latest.json"

  # 추론 코드와 슬롯 경로가 모두 채워진 슬롯만 활성 (FR-009·FR-010). 엔드포인트 이름에 모델 ID를 넣지 않는다.
  active_slots = var.inference_code_uri == "" ? {} : { for k, v in var.model_slots : k => v if v != "" }
  slot_env = {
    for k, _ in local.active_slots : k => {
      item     = split("_", k)[0]
      endpoint = "${local.name}-${replace(k, "_", "-")}"
    }
  }

  common_env = {
    RAW_BUCKET     = var.raw_bucket_name
    RESULTS_BUCKET = var.results_bucket_name
  }

  # 함수마다: 넣을 파일(zip 안 이름 → 저장소 경로), 메모리, 제한 시간, VPC 여부
  functions = {
    precheck = {
      files = {
        "precheck.py" = "${local.service_dir}/precheck.py"
        "common.py"   = "${local.service_dir}/common.py"
      }
      memory  = 256
      timeout = 30
      vpc     = false
      layers  = []
      env     = {}
    }
    features = {
      files = {
        "features.py"      = "${local.service_dir}/features.py"
        "common.py"        = "${local.service_dir}/common.py"
        "load.py"          = "${local.load_dir}/load.py"            # 012 Bronze 읽기 그대로 (research R1)
        "ktms_pipeline.py" = "${local.silver_dir}/ktms_pipeline.py" # load.py가 쓰는 008 범위 함수
      }
      memory  = 3072 # 4시간 원본을 pandas로 변환 (012 적재와 같은 크기)
      timeout = 300
      vpc     = false
      layers  = [var.pandas_layer_arn, data.aws_lambda_layer_version.rules.arn]
      env     = { FEATURE_HOURS = tostring(var.feature_hours) }
    }
    invoke = {
      files = {
        "invoke.py" = "${local.service_dir}/invoke.py"
        "common.py" = "${local.service_dir}/common.py"
      }
      memory  = 512
      timeout = 300 # 서버리스 콜드 스타트 + 재시도
      vpc     = false
      layers  = []
      env     = { SLOTS = jsonencode(local.slot_env) }
    }
    decide = {
      files = {
        "decide.py"  = "${local.service_dir}/decide.py"
        "common.py"  = "${local.service_dir}/common.py"
        "rules.json" = "${local.service_dir}/rules.json" # 판정 규칙(내용은 E, PR로 변경) — 바뀌면 코드 해시가 바뀌어 배포됨
      }
      memory  = 512
      timeout = 60
      vpc     = false
      layers  = []
      env     = {}
    }
    save = {
      files = {
        "save.py"                 = "${local.service_dir}/save.py"
        "common.py"               = "${local.service_dir}/common.py"
        "db.py"                   = "${local.load_dir}/db.py" # 012 IAM 인증 접속 그대로
        "certs/global-bundle.pem" = "${local.load_dir}/certs/global-bundle.pem"
      }
      memory  = 512
      timeout = 300 # 2026-12-04 120→300: 2슬롯 평균 25초·최대 35초, 6슬롯(설명 행 3배)이면 100초 안팎 예상. 넘기면 회차 전체 롤백
      vpc     = true
      layers  = [var.pandas_layer_arn, data.aws_lambda_layer_version.pg8000.arn]                                                # db.py가 pandas를 import
      env     = merge({ DB_USER = "tms_inference" }, var.inference_code_uri == "" ? {} : { CODE_URI = var.inference_code_uri }) # 빈 값은 Lambda가 저장하지 않아 매번 바뀜으로 잡힘
    }
  }
}

# ── 코드 ──
data "archive_file" "code" {
  for_each = local.functions

  type             = "zip"
  output_path      = "${local.service_dir}/build/${each.key}.zip"
  output_file_mode = "0666"

  dynamic "source" {
    for_each = each.value.files
    content {
      content  = file(source.value)
      filename = source.key
    }
  }
}

# ── 역할 (plan IAM 표) ──
data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  for_each = local.functions

  name               = "tms-lambda-inference-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "basic" {
  for_each = { for k, v in local.functions : k => v if !v.vpc }

  role       = aws_iam_role.lambda[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy_attachment" "vpc" {
  for_each = { for k, v in local.functions : k => v if v.vpc }

  role       = aws_iam_role.lambda[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

data "aws_iam_policy_document" "precheck" {
  statement {
    sid       = "ReadStates"
    actions   = ["s3:GetObject"]
    resources = ["${local.raw_arn}/tms_cleansys/_state/latest.json", local.state_object]
  }
  statement {
    sid       = "ListState" # 상태 파일이 없을 때 403 대신 404를 받기 위해
    actions   = ["s3:ListBucket"]
    resources = [local.results_arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["state/*"]
    }
  }
}

data "aws_iam_policy_document" "features" {
  statement {
    sid       = "ListRawKtms"
    actions   = ["s3:ListBucket"]
    resources = [local.raw_arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["tms_cleansys/*"]
    }
  }
  statement {
    sid       = "ReadRawKtms"
    actions   = ["s3:GetObject"]
    resources = ["${local.raw_arn}/tms_cleansys/*"]
  }
  statement {
    sid       = "WriteFeatures"
    actions   = ["s3:PutObject"]
    resources = [local.gold_arn.features]
  }
}

data "aws_iam_policy_document" "invoke" {
  statement {
    sid       = "ReadFeatures"
    actions   = ["s3:GetObject"]
    resources = [local.gold_arn.features]
  }
  statement {
    sid       = "WritePredictions"
    actions   = ["s3:PutObject"]
    resources = [local.gold_arn.predictions]
  }
  statement {
    sid       = "InvokeSlots"
    actions   = ["sagemaker:InvokeEndpoint"]
    resources = ["arn:aws:sagemaker:${local.region}:${local.account_id}:endpoint/${local.name}-*"]
  }
}

data "aws_iam_policy_document" "decide" {
  statement {
    sid       = "ReadInputs"
    actions   = ["s3:GetObject"]
    resources = [local.gold_arn.features, local.gold_arn.predictions]
  }
  statement {
    sid       = "WriteDecisions"
    actions   = ["s3:PutObject"]
    resources = [local.gold_arn.decisions]
  }
}

data "aws_iam_policy_document" "save" {
  statement {
    sid       = "ReadResults"
    actions   = ["s3:GetObject"]
    resources = [local.gold_arn.decisions, local.gold_arn.predictions]
  }
  statement {
    sid     = "ConnectAsInference"
    actions = ["rds-db:connect"]
    # 012와 같이 인스턴스 부분은 *, 계정 이름으로 좁힌다
    resources = ["arn:aws:rds-db:${local.region}:${local.account_id}:dbuser:*/tms_inference"]
  }
}

locals {
  policies = {
    precheck = data.aws_iam_policy_document.precheck.json
    features = data.aws_iam_policy_document.features.json
    invoke   = data.aws_iam_policy_document.invoke.json
    decide   = data.aws_iam_policy_document.decide.json
    save     = data.aws_iam_policy_document.save.json
  }
}

resource "aws_iam_role_policy" "lambda" {
  for_each = local.functions

  name   = "tms-lambda-inference-${each.key}"
  role   = aws_iam_role.lambda[each.key].id
  policy = local.policies[each.key]
}

# ── Lambda ──
resource "aws_cloudwatch_log_group" "lambda" {
  for_each = local.functions

  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 14
}

resource "aws_lambda_function" "fn" {
  for_each = local.functions

  function_name    = "${local.name}-${each.key}"
  role             = aws_iam_role.lambda[each.key].arn
  runtime          = "python3.12"
  handler          = "${each.key}.handler"
  filename         = data.archive_file.code[each.key].output_path
  source_code_hash = data.archive_file.code[each.key].output_base64sha256
  memory_size      = each.value.memory
  timeout          = each.value.timeout
  layers           = each.value.layers

  dynamic "vpc_config" {
    for_each = each.value.vpc ? [1] : []
    content {
      subnet_ids         = [for s in data.aws_subnet.app : s.id]
      security_group_ids = [data.aws_security_group.loader.id]
    }
  }

  environment {
    variables = merge(local.common_env, each.value.env)
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy_attachment.basic,
    aws_iam_role_policy_attachment.vpc,
  ]
}
