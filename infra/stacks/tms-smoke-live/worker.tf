# B의 작업자 PC가 쓰는 전용 사용자 (spec 022, FR-006·FR-007, data-model §3).
#
# - 접근 키(aws_iam_access_key)는 만들지 않는다. 사람이 발급해 작업자 PC 프로필에만 두고
#   90일마다 바꾼다(상태 파일에 비밀 키가 남지 않게, research R7).
# - 지우기·다른 버킷·IVS 관리 권한은 없다. 같은 이름으로 다시 올리면 덮어쓴다.

resource "aws_iam_user" "worker" {
  name = "tms-smoke-live-worker"
}

data "aws_iam_policy_document" "worker" {
  # 카메라마다 smoke-live/<camera>/{status,runs,events,snapshots}/ (2026-12-09, 카메라 3대)
  statement {
    sid       = "WriteRecords"
    actions   = ["s3:PutObject"]
    resources = local.record_write_arns
  }

  # 송출을 켤지 판단하려고 시청 신호만 본다.
  statement {
    sid       = "ListViewers"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.live.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = local.viewer_prefixes
    }
  }

  statement {
    sid       = "ReadViewers"
    actions   = ["s3:GetObject"]
    resources = local.viewer_object_arns
  }

  statement {
    sid       = "ReadStreamKey"
    actions   = ["ssm:GetParameter"]
    resources = local.stream_key_arns
  }

  statement {
    sid       = "DecryptStreamKey"
    actions   = ["kms:Decrypt"]
    resources = ["arn:aws:kms:ap-northeast-2:${local.account_id}:key/*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.ap-northeast-2.amazonaws.com"]
    }
    condition {
      test     = "ForAnyValue:StringEquals"
      variable = "kms:ResourceAliases"
      values   = ["alias/aws/ssm"]
    }
  }
}

resource "aws_iam_user_policy" "worker" {
  name   = "tms-smoke-live-worker"
  user   = aws_iam_user.worker.name
  policy = data.aws_iam_policy_document.worker.json
}
