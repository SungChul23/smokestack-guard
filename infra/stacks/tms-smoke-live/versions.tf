terraform {
  required_version = "~> 1.15.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    # 경고 메일 Lambda 코드 묶기(alert.tf)
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
  }
}

provider "aws" {
  region = "ap-northeast-2"

  default_tags {
    tags = {
      project    = "tms"
      managed_by = "terraform"
      stack      = "tms-smoke-live"
    }
  }
}

data "aws_caller_identity" "current" {}
