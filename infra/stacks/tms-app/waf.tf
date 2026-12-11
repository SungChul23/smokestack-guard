# ALB 앞 WAF (리전 WebACL). alb_enabled와 waf_enabled가 둘 다 켜져 있을 때만 만든다.
#
# - 목적: 에이전트(/agent/*) 한 번이 Bedrock 호출이라 반복 호출을 ALB 앞에서 자른다. 함께 흔한 L7 공격 패턴을 거른다.
#   대량 패킷(L3/L4) 공격은 Shield Standard가 ALB·CloudFront에 자동으로 막는다(무료). WAF는 요청 내용(L7)을 본다.
# - 화면(CloudFront + S3 정적 파일)에는 붙이지 않는다. CloudFront용 ACL은 us-east-1에 따로 만들어야 하고 비용이 두 배다.
# - 속도 제한은 IP 기준이고 5분 창이다. 에이전트 질문(POST)·CCTV(폴링이 잦음)·나머지를 따로 센다.
#   같은 공인 IP(시연장 와이파이)의 여러 명은 함께 세진다. 사용자별 제한(1분 5회)은 앱이 따로 한다.
# - 비용: ACL $5 + 규칙 6개 × $1 + 요청 100만 건당 $0.60 → 월 약 $11 (서울).

locals {
  waf_on = var.alb_enabled && var.waf_enabled

  # 관리형 규칙: 이름, 우선순위, 차단 대신 셀 규칙(오탐이 나는 것)
  waf_managed = {
    AWSManagedRulesAmazonIpReputationList = { priority = 10, count_rules = [] }
    # 본문 8KB 넘는 요청을 막는 규칙은 리포트 저장 같은 긴 본문을 막을 수 있어 세기만 한다
    AWSManagedRulesCommonRuleSet         = { priority = 20, count_rules = ["SizeRestrictions_BODY"] }
    AWSManagedRulesKnownBadInputsRuleSet = { priority = 30, count_rules = [] }
  }
}

resource "aws_wafv2_web_acl" "alb" {
  count = local.waf_on ? 1 : 0

  name        = "tms-alb"
  description = "ALB WAF - managed rules, per-IP rate limits, agent stricter" # WAF 설명은 영문·숫자와 + = : # @ / - , . 만 된다(괄호 안 됨)
  scope       = "REGIONAL"

  default_action {
    allow {}
  }

  # 에이전트 질문(POST /agent/*): IP당 5분 waf_agent_limit회. 앱은 사용자당 1분 5회(5분 25회)라 몇 명분 여유
  rule {
    name     = "rate-agent-post"
    priority = 0

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit                 = var.waf_agent_limit
        evaluation_window_sec = 300
        aggregate_key_type    = "IP"

        scope_down_statement {
          and_statement {
            statement {
              byte_match_statement {
                search_string         = "POST"
                positional_constraint = "EXACTLY"
                field_to_match {
                  method {}
                }
                text_transformation {
                  priority = 0
                  type     = "NONE"
                }
              }
            }
            statement {
              byte_match_statement {
                search_string         = "/agent/"
                positional_constraint = "STARTS_WITH"
                field_to_match {
                  uri_path {}
                }
                text_transformation {
                  priority = 0
                  type     = "NONE"
                }
              }
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "tms-alb-rate-agent-post"
      sampled_requests_enabled   = true
    }
  }

  # CCTV(/api/smoke-live/*): 보는 사람 한 명이 상태 2초·사건 5초·추세 5초마다 불러 5분 약 700회. 따로 센다
  rule {
    name     = "rate-smoke-live"
    priority = 1

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit                 = var.waf_smoke_live_limit
        evaluation_window_sec = 300
        aggregate_key_type    = "IP"

        scope_down_statement {
          byte_match_statement {
            search_string         = "/api/smoke-live/"
            positional_constraint = "STARTS_WITH"
            field_to_match {
              uri_path {}
            }
            text_transformation {
              priority = 0
              type     = "NONE"
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "tms-alb-rate-smoke-live"
      sampled_requests_enabled   = true
    }
  }

  # 나머지(CCTV 제외): IP당 5분 waf_all_limit회. 대시보드는 화면 열 때 몇십 회 + 예측 5분마다라 평소 5분 100회 안쪽
  rule {
    name     = "rate-other"
    priority = 2

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit                 = var.waf_all_limit
        evaluation_window_sec = 300
        aggregate_key_type    = "IP"

        scope_down_statement {
          not_statement {
            statement {
              byte_match_statement {
                search_string         = "/api/smoke-live/"
                positional_constraint = "STARTS_WITH"
                field_to_match {
                  uri_path {}
                }
                text_transformation {
                  priority = 0
                  type     = "NONE"
                }
              }
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "tms-alb-rate-other"
      sampled_requests_enabled   = true
    }
  }

  dynamic "rule" {
    for_each = local.waf_managed
    content {
      name     = rule.key
      priority = rule.value.priority

      override_action {
        none {}
      }

      statement {
        managed_rule_group_statement {
          vendor_name = "AWS"
          name        = rule.key

          dynamic "rule_action_override" {
            for_each = rule.value.count_rules
            content {
              name = rule_action_override.value
              action_to_use {
                count {}
              }
            }
          }
        }
      }

      visibility_config {
        cloudwatch_metrics_enabled = true
        metric_name                = "tms-alb-${rule.key}"
        sampled_requests_enabled   = true
      }
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "tms-alb"
    sampled_requests_enabled   = true
  }
}

resource "aws_wafv2_web_acl_association" "alb" {
  count = local.waf_on ? 1 : 0

  resource_arn = aws_lb.main[0].arn
  web_acl_arn  = aws_wafv2_web_acl.alb[0].arn
}

# 막힌 요청만 기록한다(허용 요청까지 남기면 로그 비용만 는다). 로그 그룹 이름은 aws-waf-logs-로 시작해야 한다.
resource "aws_cloudwatch_log_group" "waf" {
  count = local.waf_on ? 1 : 0

  name              = "aws-waf-logs-tms-alb"
  retention_in_days = 14
}

resource "aws_wafv2_web_acl_logging_configuration" "alb" {
  count = local.waf_on ? 1 : 0

  resource_arn            = aws_wafv2_web_acl.alb[0].arn
  log_destination_configs = [aws_cloudwatch_log_group.waf[0].arn]

  # 로그인 토큰은 남기지 않는다
  redacted_fields {
    single_header {
      name = "authorization"
    }
  }

  logging_filter {
    default_behavior = "DROP"

    filter {
      behavior    = "KEEP"
      requirement = "MEETS_ANY"
      condition {
        action_condition {
          action = "BLOCK"
        }
      }
    }
  }
}
