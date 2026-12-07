# 사이트 API 서버(dashboard-api)가 기록을 읽고 시청 신호를 쓴다 (spec 022, FR-008, data-model §3).
#
# - 서버 역할 tms-app-server는 tms-app 스택이 만든다. 여기서는 이름으로 찾아 인라인 정책 하나만 붙인다
#   (016 tms-rag/agent_access.tf와 같은 방식). tms-app의 정책 tms-app-server와 따로 관리되어
#   서로 덮어쓰지 않으므로, #106 머지 뒤 tms-app을 다시 적용해도 이 정책은 남는다(research R1).
# - /tms/app/* 읽기와 alias/aws/ssm 복호화는 tms-app 정책에 이미 있다. 여기서는 재생 서명 비밀 키 읽기만 더한다.

data "aws_iam_role" "app_server" {
  name = "tms-app-server"
}

data "aws_iam_policy_document" "api" {
  statement {
    sid       = "ListRecords"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.live.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = [local.prefix, "${local.prefix}*"]
    }
  }

  statement {
    sid       = "ReadRecords"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.live.arn}/${local.prefix}*"]
  }

  statement {
    sid       = "WriteViewers"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.live.arn}/${local.prefix}control/viewers/*"]
  }

  statement {
    sid       = "ReadPlaybackKey"
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:ap-northeast-2:${local.account_id}:parameter/tms/smoke-live/playback-private-key"]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "tms-smoke-live-api"
  role   = data.aws_iam_role.app_server.id
  policy = data.aws_iam_policy_document.api.json
}
