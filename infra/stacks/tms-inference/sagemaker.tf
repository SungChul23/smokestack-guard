# SageMaker 서버리스 슬롯 (spec 019 US4, research R4).
# 추론 코드(inference_code_uri)와 슬롯 경로(model_slots)가 모두 채워진 슬롯만 만든다(local.active_slots).
# 둘 중 하나라도 비면 아래 자원은 0개이고 비용도 없다. 추론 코드(inference.py)는 E가 작성해 결과 버킷 code/<버전>/에 올린다.

locals {
  sagemaker_on = length(local.active_slots) > 0

  # s3://버킷/키 → arn:aws:s3:::버킷/키
  model_object_arns = [for _, uri in local.active_slots : "arn:aws:s3:::${trimprefix(uri, "s3://")}"]
  code_object_arn   = var.inference_code_uri == "" ? null : "arn:aws:s3:::${trimprefix(var.inference_code_uri, "s3://")}"

  # 모델·설정은 바꿀 수 없어 내용이 바뀌면 새 이름으로 만들고(create_before_destroy) 엔드포인트가 새 설정으로 넘어간다
  model_names = {
    for k, uri in local.active_slots : k => "${local.slot_env[k].endpoint}-${substr(md5(join("|", [uri, var.inference_code_uri, var.sklearn_image_uri])), 0, 8)}"
  }
  endpoint_config_names = {
    for k, _ in local.active_slots : k => "${local.model_names[k]}-${var.serverless_memory_mb}-${var.serverless_max_concurrency}"
  }
  # 이미지 저장소(계정·이름)는 이미지 주소에서 뽑는다 (ECR 받기 권한 범위)
  image_repo_arn = format("arn:aws:ecr:%s:%s:repository/%s",
    local.region,
    split(".", var.sklearn_image_uri)[0],
  split(":", split("/", var.sklearn_image_uri)[1])[0])
}

# ── 실행 역할 (모델·코드 받기, 이미지 받기, 엔드포인트 로그) ──
data "aws_iam_policy_document" "sagemaker_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["sagemaker.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "sagemaker" {
  count = local.sagemaker_on ? 1 : 0

  name               = "tms-sagemaker-inference"
  assume_role_policy = data.aws_iam_policy_document.sagemaker_assume.json
}

data "aws_iam_policy_document" "sagemaker" {
  count = local.sagemaker_on ? 1 : 0

  statement {
    sid       = "ReadModelsAndCode"
    actions   = ["s3:GetObject"]
    resources = concat(local.model_object_arns, [local.code_object_arn])
  }
  statement {
    sid       = "EcrToken"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # 이 동작은 자원을 좁힐 수 없다
  }
  statement {
    sid       = "PullImage"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [local.image_repo_arn]
  }
  statement {
    sid       = "EndpointLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["arn:aws:logs:${local.region}:${local.account_id}:log-group:/aws/sagemaker/Endpoints/${local.name}-*:*"]
  }
  statement {
    sid       = "ContainerMetrics" # 컨테이너가 남기는 기본 지표
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["/aws/sagemaker/Endpoints"]
    }
  }
}

resource "aws_iam_role_policy" "sagemaker" {
  count = local.sagemaker_on ? 1 : 0

  name   = "tms-sagemaker-inference"
  role   = aws_iam_role.sagemaker[0].id
  policy = data.aws_iam_policy_document.sagemaker[0].json
}

# ── 슬롯별 자원 ──
resource "aws_cloudwatch_log_group" "endpoint" {
  for_each = local.active_slots

  name              = "/aws/sagemaker/Endpoints/${local.slot_env[each.key].endpoint}"
  retention_in_days = 14
}

resource "aws_sagemaker_model" "slot" {
  for_each = local.active_slots

  name               = local.model_names[each.key]
  execution_role_arn = aws_iam_role.sagemaker[0].arn

  primary_container {
    image          = var.sklearn_image_uri
    model_data_url = each.value # E 학습 결과 model.tar.gz (model.joblib · metadata.json · metrics.json)
    environment = {
      SAGEMAKER_SUBMIT_DIRECTORY    = var.inference_code_uri # code/<버전>/sourcedir.tar.gz (inference.py + requirements.txt)
      SAGEMAKER_PROGRAM             = "inference.py"
      SAGEMAKER_CONTAINER_LOG_LEVEL = "20"
      SAGEMAKER_REGION              = local.region
    }
  }

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [aws_iam_role_policy.sagemaker]
}

resource "aws_sagemaker_endpoint_configuration" "slot" {
  for_each = local.active_slots

  name = local.endpoint_config_names[each.key]

  production_variants {
    variant_name = "AllTraffic"
    model_name   = aws_sagemaker_model.slot[each.key].name

    serverless_config {
      memory_size_in_mb = var.serverless_memory_mb
      max_concurrency   = var.serverless_max_concurrency
    }
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_sagemaker_endpoint" "slot" {
  for_each = local.active_slots

  name                 = local.slot_env[each.key].endpoint # tms-inference-<슬롯> (invoke Lambda 권한과 SLOTS가 이 이름을 쓴다)
  endpoint_config_name = aws_sagemaker_endpoint_configuration.slot[each.key].name

  depends_on = [aws_cloudwatch_log_group.endpoint]
}
