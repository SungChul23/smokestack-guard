# IVS(영상) 전용 월 예산 (spec 022, FR-011, research R8). tms-foundation을 고치지 않으려고 여기 둔다.
# 크레딧을 빼기 전 금액으로 본다(tms-foundation과 같은 방식).
# 서비스 이름이 청구서와 다르면 0으로 보인다 — 첫 송출 다음 날 Cost Explorer에서 확인한다(quickstart §7).

resource "aws_budgets_budget" "ivs" {
  name         = "tms-smoke-live-ivs"
  budget_type  = "COST"
  limit_amount = tostring(var.ivs_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "Service"
    values = ["Amazon Interactive Video Service"]
  }

  cost_types {
    include_credit = false
    include_refund = false
  }

  dynamic "notification" {
    for_each = [80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.alert_email]
    }
  }
}
