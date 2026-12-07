# 추론 서빙 이미지 저장소 (research R16). 이미지는 services/tms-inference/serving-image/Dockerfile로 사람이 빌드·푸시한다.
resource "aws_ecr_repository" "serving" {
  name                 = "${local.name}-serving"
  image_tag_mutability = "IMMUTABLE" # 같은 태그를 다시 쓰지 않는다 (모델 이름 해시가 이미지 주소를 보므로 태그를 바꾸면 새 모델)

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "serving" {
  repository = aws_ecr_repository.serving.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "최근 5개만 보관"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}
