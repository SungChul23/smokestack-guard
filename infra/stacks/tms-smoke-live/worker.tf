# B의 작업자 PC가 쓰는 전용 사용자 (spec 022, FR-006·FR-007, data-model §3).
#
# - 접근 키(aws_iam_access_key)는 만들지 않는다. 사람이 발급해 작업자 PC 프로필에만 두고
#   90일마다 바꾼다(상태 파일에 비밀 키가 남지 않게, research R7).
# - 지우기·다른 버킷·IVS 관리 권한은 없다. 같은 이름으로 다시 올리면 덮어쓴다.

resource "aws_iam_user" "worker" {
  name = "tms-smoke-live-worker"
}

data "aws_iam_policy_document" "worker" {
  # events/는 B의 요청 목록에는 없었지만 계약(s3-layout.md)에 작업자 쓰기 경로로 있어 포함한다. B 확인.
  statement {
    sid     = "WriteRecords"
    actions = ["s3:PutObject"]
    resources = [
      "${aws_s3_bucket.live.arn}/${local.prefix}status/*",
      "${aws_s3_bucket.live.arn}/${local.prefix}runs/*",
      "${aws_s3_bucket.live.arn}/${local.prefix}events/*",
      "${aws_s3_bucket.live.arn}/${local.prefix}snapshots/*",
    ]
  }

  # 송출을 켤지 판단하려고 시청 신호만 본다.
  statement {
    sid       = "ListViewers"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.live.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["${local.prefix}control/viewers/", "${local.prefix}control/viewers/*"]
    }
  }

  statement {
    sid       = "ReadViewers"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.live.arn}/${local.prefix}control/viewers/*"]
  }

  statement {
    sid       = "ReadStreamKey"
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:ap-northeast-2:${local.account_id}:parameter/tms/smoke-live/ivs-stream-key"]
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
