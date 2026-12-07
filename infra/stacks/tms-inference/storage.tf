# 추론 결과 버킷 (spec 019 FR-027, research R12). 원본·학습 버킷과 분리한다.
#   gold/features/     판정 대상(피처) — 원본에서 다시 계산 가능, features_retention_days 뒤 삭제
#   gold/predictions/  엔드포인트 응답 원문 — 정본, 지우지 않음
#   gold/decisions/    최종 판정 — 정본, 지우지 않음
#   state/latest.json  마지막 성공 실행
#   code/<버전>/       추론 코드 (E 작성, 사람이 올림, 덮어쓰지 않음)

resource "aws_s3_bucket" "results" {
  bucket = var.results_bucket_name
}

resource "aws_s3_bucket_public_access_block" "results" {
  bucket = aws_s3_bucket.results.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "results" {
  bucket = aws_s3_bucket.results.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "results" {
  bucket = aws_s3_bucket.results.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# 실수로 덮어쓴 판정·예측·추론 코드를 되돌릴 수 있게
resource "aws_s3_bucket_versioning" "results" {
  bucket = aws_s3_bucket.results.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "results" {
  bucket = aws_s3_bucket.results.id

  rule {
    id     = "features-expire"
    status = "Enabled"

    filter {
      prefix = "gold/features/"
    }

    expiration {
      days = var.features_retention_days
    }

    noncurrent_version_expiration {
      noncurrent_days = 1
    }
  }

  # 덮어쓴 이전 버전(state/latest.json 등)은 30일만 둔다. 현재 버전은 지우지 않는다.
  rule {
    id     = "noncurrent-30d"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 30
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.results]
}
