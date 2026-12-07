# 연기 라이브 기록 버킷 (spec 022, FR-004·FR-005). 원본 TMS 버킷과 따로다.
# 경로와 형식은 B의 계약(specs/b-collection/105-smoke-live-relay/contracts/s3-layout.md)을 따른다.
# - 버전 관리를 켜지 않는다: status/latest.json을 5초마다 덮어써 지난 버전이 쌓이기만 한다(research R6).
# - 수명 주기는 사진 30일·시청 신호 1일 두 규칙만 둔다. status·runs·events는 남긴다.

locals {
  account_id  = data.aws_caller_identity.current.account_id
  bucket_name = "smokestack-vision-live-${local.account_id}"
  prefix      = "smoke-live/"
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

  rule {
    id     = "snapshots-30d"
    status = "Enabled"
    filter {
      prefix = "${local.prefix}snapshots/"
    }
    expiration {
      days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  rule {
    id     = "viewers-1d"
    status = "Enabled"
    filter {
      prefix = "${local.prefix}control/viewers/"
    }
    expiration {
      days = 1
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}
