# Opt-in budget only; no automatic spending actions or subscriber creation.
resource "aws_budgets_budget" "finops_monthly" {
  count = var.finops_enable_budget ? 1 : 0

  account_id   = data.aws_caller_identity.current.account_id
  name         = "${local.name}-monthly-cost"
  budget_type  = "COST"
  limit_amount = tostring(var.finops_monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "cost_filter" {
    for_each = var.finops_budget_scope == "linked-account" ? [1] : []
    content {
      name   = "LinkedAccount"
      values = [data.aws_caller_identity.current.account_id]
    }
  }

  dynamic "notification" {
    for_each = {
      actual_50    = ["ACTUAL", 50]
      actual_80    = ["ACTUAL", 80]
      actual_100   = ["ACTUAL", 100]
      forecast_100 = ["FORECASTED", 100]
    }
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = tonumber(notification.value[1])
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value[0]
      subscriber_sns_topic_arns  = [var.finops_budget_sns_topic_arn]
    }
  }

  lifecycle {
    prevent_destroy = true
    precondition {
      condition = (
        var.finops_monthly_budget_usd > 0 &&
        contains(["account-total", "linked-account"], var.finops_budget_scope) &&
        can(regex("^arn:aws:sns:${var.aws_region}:${data.aws_caller_identity.current.account_id}:[A-Za-z0-9_-]+$", var.finops_budget_sns_topic_arn))
      )
      error_message = "Budget requires explicit scope, positive approved limit and existing same-account SNS topic."
    }
  }
}
