# Independent frontend availability notification path.
# The ALB metric detects zero healthy Nginx targets even while the application is down.
# Reuse the existing monitoring CMK so CloudWatch can publish encrypted alert messages without creating another key.
resource "aws_sns_topic" "frontend_alerts" {
  name              = "${local.name}-frontend-alerts"
  kms_master_key_id = aws_kms_key.monitoring_task_events.arn
  tags              = merge(local.global_tags, { Component = "frontend-alerting" })
}

resource "aws_sns_topic_policy" "frontend_alerts" {
  arn = aws_sns_topic.frontend_alerts.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AccountAdministration"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:TagResource", "sns:UntagResource", "sns:ListTagsForResource"]
        Resource  = aws_sns_topic.frontend_alerts.arn
      },
      {
        Sid       = "AllowCloudWatchAlarmPublish"
        Effect    = "Allow"
        Principal = { Service = "cloudwatch.amazonaws.com" }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.frontend_alerts.arn
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.current.account_id
          }
          ArnEquals = {
            "aws:SourceArn" = "arn:aws:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${local.name}-frontend-no-healthy-targets"
          }
        }
      }
    ]
  })
}

resource "aws_cloudwatch_metric_alarm" "frontend_no_healthy_targets" {
  count               = var.enable_public_alb ? 1 : 0
  alarm_name          = "${local.name}-frontend-no-healthy-targets"
  alarm_description   = "NOVA frontend has no healthy Nginx targets. Sends ALARM and recovery notifications."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  # AWS reports HealthyHostCount only while targets are registered; an empty target group therefore means DOWN.
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.frontend_alerts.arn]
  ok_actions          = [aws_sns_topic.frontend_alerts.arn]

  dimensions = {
    LoadBalancer = aws_lb.this[0].arn_suffix
    TargetGroup  = aws_lb_target_group.frontend[0].arn_suffix
  }

  depends_on = [aws_ecs_service.frontend, aws_sns_topic_policy.frontend_alerts]
}

output "frontend_alerts_sns_topic_arn" {
  description = "SNS topic for frontend down and recovery email notifications. Confirm an email subscription after deployment."
  value       = aws_sns_topic.frontend_alerts.arn
}
