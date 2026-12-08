# 팀원이 본인 IAM 사용자로 연기 라이브를 콘솔에서 보고 로컬에서 시험하는 그룹 (spec 022 이후 추가, 2026-12-08)
#
# - 작업자 사용자(worker.tf)와 같은 기록 범위: smoke-live/ 4개 경로 쓰기, 시청 신호 읽기, 송출 키(SSM) 읽기.
#   여기에 이 채널 하나의 IVS 보기(채널·스트림·세션·재생 키)와 송출 멈추기, 기록 경로 전체 읽기를 더한다.
# - 채널·키 만들기/지우기, 녹화 설정, 재생 비밀 키(/tms/smoke-live/playback-private-key) 읽기, 무엇이든 지우기는 주지 않는다.
#   채널을 콘솔에서 새로 만들면 이 스택 상태와 월 예산($50) 밖으로 나가기 때문이다.
# - 그룹은 늘 있고 구성원은 변수(사용자 이름은 비밀 아님). 접근 키는 각자 본인 것.

resource "aws_iam_group" "live_users" {
  name = "tms-smoke-live-users"
}

resource "aws_iam_group_membership" "live_users" {
  name  = "tms-smoke-live-users"
  group = aws_iam_group.live_users.name
  users = var.smoke_live_user_names
}

data "aws_iam_policy_document" "live_users" {
  # 콘솔 IVS 화면의 채널 목록·스트림 목록은 자원 단위로 좁힐 수 없다(List*). 읽기만이다.
  statement {
    sid       = "IvsList"
    actions   = ["ivs:ListChannels", "ivs:ListStreams", "ivs:ListPlaybackKeyPairs"]
    resources = ["*"]
  }

  # 이 채널 하나: 상태·세션 보기, 시험 중 송출 끊기
  statement {
    sid = "IvsThisChannel"
    actions = [
      "ivs:GetChannel",
      "ivs:GetStream",
      "ivs:ListStreamSessions",
      "ivs:GetStreamSession",
      "ivs:StopStream",
      "ivs:ListTagsForResource",
    ]
    resources = [aws_ivs_channel.live.arn]
  }

  statement {
    sid       = "IvsPlaybackKeyView"
    actions   = ["ivs:GetPlaybackKeyPair"]
    resources = [aws_ivs_playback_key_pair.live.arn]
  }

  # 콘솔 스트림 상태 그래프(수신 비트레이트 등)
  statement {
    sid       = "IvsMetrics"
    actions   = ["cloudwatch:GetMetricData", "cloudwatch:ListMetrics"]
    resources = ["*"]
  }

  statement {
    sid       = "ListLiveRecords"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.live.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = [local.prefix, "${local.prefix}*"]
    }
  }

  statement {
    sid       = "ReadLiveRecords"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.live.arn}/${local.prefix}*"]
  }

  # 작업자와 같은 쓰기 경로(로컬에서 작업자 코드를 돌려 볼 때). control/viewers/는 사이트 API만 쓴다.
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

resource "aws_iam_group_policy" "live_users" {
  name   = "tms-smoke-live-users"
  group  = aws_iam_group.live_users.name
  policy = data.aws_iam_policy_document.live_users.json
}
