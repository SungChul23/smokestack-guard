# 연기 라이브 기록 버킷 (spec 022, FR-004·FR-005). 원본 TMS 버킷과 따로다.
# 경로와 형식은 B의 계약(specs/b-collection/105-smoke-live-relay/contracts/s3-layout.md)을 따른다.
# - 버전 관리를 켜지 않는다: status/latest.json을 5초마다 덮어써 지난 버전이 쌓이기만 한다(research R6).
# - 수명 주기는 카메라마다 사진 30일·시청 신호 1일 두 규칙만 둔다. status·runs·events는 남긴다.
#   수명 주기 필터는 앞부분(prefix)만 되고 와일드카드(smoke-live/*/snapshots/)가 안 돼 카메라마다 만든다.
# - 2026-12-09부터 경로는 smoke-live/<camera>/… (카메라 3대). 그 전 smoke-live/status/… 등은 시험 기록이라 그대로 둔다.

locals {
  account_id  = data.aws_caller_identity.current.account_id
  bucket_name = "smokestack-vision-live-${local.account_id}"
  prefix      = "smoke-live/"

  # 카메라 id → { name, prefix = "smoke-live/<id>/" }. for_each·권한·설정이 모두 이 목록에서 나온다.
  cameras = { for c in var.cameras : c.id => { name = c.name, prefix = "${local.prefix}${c.id}/" } }

  # 권한에 쓰는 경로. 카메라 자리는 * (smoke-live/<camera>/…).
  # 카메라마다 나열하면 작업자 사용자 인라인 정책 한도(2,048바이트)를 넘는다(2026-12-09 apply에서 확인).
  # 범위는 여전히 이 버킷의 smoke-live/ 아래 기록 폴더·송출 키 자리뿐이고, 카메라가 늘어도 정책이 그대로다.
  # alerts: 경고 기록(spec 106), 경고마다 한 번 쓰고 덮어쓰지 않는다. 메일은 alert.tf가 보낸다
  record_write_arns  = [for d in ["status", "runs", "events", "snapshots", "alerts"] : "${aws_s3_bucket.live.arn}/${local.prefix}*/${d}/*"]
  viewer_prefixes    = ["${local.prefix}*/control/viewers/", "${local.prefix}*/control/viewers/*"]
  viewer_object_arns = ["${aws_s3_bucket.live.arn}/${local.prefix}*/control/viewers/*"]
  stream_key_arns    = ["arn:aws:ssm:ap-northeast-2:${local.account_id}:parameter/tms/smoke-live/ivs-stream-key/*"]
}

resource "aws_s3_bucket" "live" {
  bucket = local.bucket_name
}

resource "aws_s3_bucket_public_access_block" "live" {
  bucket                  = aws_s3_bucket.live.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "live" {
  bucket = aws_s3_bucket.live.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "live" {
  bucket = aws_s3_bucket.live.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "live" {
  bucket = aws_s3_bucket.live.id

  dynamic "rule" {
    for_each = local.cameras
    content {
      id     = "${rule.key}-snapshots-30d"
      status = "Enabled"
      filter {
        prefix = "${rule.value.prefix}snapshots/"
      }
      expiration {
        days = 30
      }
      abort_incomplete_multipart_upload {
        days_after_initiation = 1
      }
    }
  }

  dynamic "rule" {
    for_each = local.cameras
    content {
      id     = "${rule.key}-viewers-1d"
      status = "Enabled"
      filter {
        prefix = "${rule.value.prefix}control/viewers/"
      }
      expiration {
        days = 1
      }
      abort_incomplete_multipart_upload {
        days_after_initiation = 1
      }
    }
  }
}
