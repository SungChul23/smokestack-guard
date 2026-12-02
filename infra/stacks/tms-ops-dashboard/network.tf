# Quick → 비공개 RDS 연결 (020 research R4)
# Quick이 db 서브넷 두 곳(AZ a·c)에 네트워크 인터페이스를 만든다. 보안 그룹 tms-quick은 tms-network 스택이 만든다.

data "aws_vpc" "main" {
  tags = { Name = "tms-vpc" }
}

data "aws_subnet" "db" {
  for_each = toset(["db-a", "db-c"])

  vpc_id = data.aws_vpc.main.id
  tags   = { Name = "tms-${each.key}" }
}

data "aws_security_group" "quick" {
  vpc_id = data.aws_vpc.main.id
  name   = "tms-quick"
}

data "aws_iam_policy_document" "quick_vpc_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["quicksight.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "quick_vpc" {
  name               = "tms-quick-vpc"
  description        = "Quick VPC connection execution role - creates Quick network interfaces in db subnets (020)"
  assume_role_policy = data.aws_iam_policy_document.quick_vpc_trust.json
}

# 공식 문서(vpc-creating-a-connection-in-quicksight-console)의 최소 권한 그대로다. 문서 예시가 Resource "*"이고,
# 좁혔다가 연결 생성이 실패하면 원인 찾기가 어려워 문서대로 둔다(인터페이스는 지정한 서브넷·보안 그룹에만 생긴다).
data "aws_iam_policy_document" "quick_vpc" {
  statement {
    sid = "QuickNetworkInterfaces"
    actions = [
      "ec2:CreateNetworkInterface",
      "ec2:ModifyNetworkInterfaceAttribute",
      "ec2:DeleteNetworkInterface",
      "ec2:DescribeSubnets",
      "ec2:DescribeSecurityGroups",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "quick_vpc" {
  name   = "tms-quick-vpc"
  role   = aws_iam_role.quick_vpc.id
  policy = data.aws_iam_policy_document.quick_vpc.json
}

resource "aws_quicksight_vpc_connection" "this" {
  vpc_connection_id  = "tms-ops-dashboard"
  name               = "tms-ops-dashboard"
  role_arn           = aws_iam_role.quick_vpc.arn
  subnet_ids         = [for k in ["db-a", "db-c"] : data.aws_subnet.db[k].id]
  security_group_ids = [data.aws_security_group.quick.id]

  depends_on = [aws_iam_role_policy.quick_vpc]
}
