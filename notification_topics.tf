# Prepare dedicated topics first. Wiring and subscribers are separately approved.
locals {
  nova_notification_sources = var.enable_managed_notification_topics ? {
    monitoring = {
      service = "cloudwatch.amazonaws.com"
      sources = [for suffix in ["grafana-no-healthy-target", "alb-503", "collector-heartbeat-missing", "collector-cycle-failure", "grafana-invalid-password"] : "arn:aws:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${local.name}-${suffix}"]
    }
    budget = {
      service = "budgets.amazonaws.com"
      sources = ["arn:aws:budgets::${data.aws_caller_identity.current.account_id}:*"]
    }
  } : {}
}

resource "aws_kms_key" "notification_topics" {
  for_each                = local.nova_notification_sources
  description             = "NOVA ${each.key} SNS encryption"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableAccountIAM"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "AllowNotificationProducer"
        Effect    = "Allow"
        Principal = { Service = each.value.service }
        Action    = ["kms:Decrypt", "kms:GenerateDataKey*"]
        Resource  = "*"
      }
    ]
  })
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = var.observability_cost_approved && var.environment == "dev"
      error_message = "Approve the dedicated SNS and KMS cost in the reviewed dev root."
    }
  }
}

resource "aws_sns_topic" "nova_notifications" {
  for_each          = local.nova_notification_sources
  name              = "${local.name}-${each.key}-notifications"
  kms_master_key_id = aws_kms_key.notification_topics[each.key].arn
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_sns_topic_policy" "nova_notifications" {
  for_each = local.nova_notification_sources
  arn      = aws_sns_topic.nova_notifications[each.key].arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AccountAdministration"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:TagResource", "sns:UntagResource", "sns:ListTagsForResource"]
        Resource  = aws_sns_topic.nova_notifications[each.key].arn
      },
      {
        Sid       = "ScopedProducer"
        Effect    = "Allow"
        Principal = { Service = each.value.service }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.nova_notifications[each.key].arn
        Condition = {
          StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
          ArnLike      = { "aws:SourceArn" = each.value.sources }
        }
      }
    ]
  })
}

output "nova_notification_topic_arns" {
  description = "Review subscriptions and KMS policy before explicitly wiring existing alarm and budget variables."
  value       = { for k, topic in aws_sns_topic.nova_notifications : k => topic.arn }
}
