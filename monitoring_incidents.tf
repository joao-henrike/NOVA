# Independent incident evidence: the monitoring UI may itself be unavailable.
resource "aws_cloudwatch_metric_alarm" "grafana_no_healthy_target" {
  count               = var.enable_public_alb ? 1 : 0
  alarm_name          = "${local.name}-grafana-no-healthy-target"
  alarm_description   = "Grafana has no healthy ALB target; expected during intentional shutdown."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_actions       = local.monitoring_alarm_actions
  ok_actions          = local.monitoring_alarm_actions
  dimensions = {
    LoadBalancer = aws_lb.this[0].arn_suffix
    TargetGroup  = aws_lb_target_group.grafana[0].arn_suffix
  }
}

resource "aws_cloudwatch_metric_alarm" "monitoring_alb_503" {
  count               = var.enable_public_alb ? 1 : 0
  alarm_name          = "${local.name}-alb-503"
  alarm_description   = "ALB-generated HTTP 503 across all routes; correlate with target health."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_ELB_503_Count"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.monitoring_alarm_actions
  ok_actions          = local.monitoring_alarm_actions
  dimensions = {
    LoadBalancer = aws_lb.this[0].arn_suffix
  }
}

resource "aws_kms_key" "monitoring_task_events" {
  description             = "Encrypt NOVA monitoring incident records"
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
        Sid       = "AllowCloudWatchLogs"
        Effect    = "Allow"
        Principal = { Service = "logs.${var.aws_region}.amazonaws.com" }
        Action    = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey"]
        Resource  = "*"
        Condition = {
          ArnEquals = {
            "kms:EncryptionContext:aws:logs:arn" = "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/events/${local.name}/monitoring-task-stops"
          }
        }
      },
      {
        Sid       = "AllowCloudWatchAlarmsForFrontendSNS"
        Effect    = "Allow"
        Principal = { Service = "cloudwatch.amazonaws.com" }
        Action    = ["kms:Decrypt", "kms:GenerateDataKey*"]
        Resource  = "*"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.current.account_id
          }
          ArnLike = {
            "aws:SourceArn" = "arn:aws:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${local.name}-frontend-no-healthy-targets"
          }
        }
      }
    ]
  })
  tags = merge(local.global_tags, { Component = "monitoring" })
}

resource "aws_cloudwatch_log_group" "monitoring_task_events" {
  name              = "/aws/events/${local.name}/monitoring-task-stops"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.monitoring_task_events.arn
  tags              = merge(local.global_tags, { Component = "monitoring" })
}

resource "aws_cloudwatch_event_rule" "monitoring_task_stopped" {
  name        = "${local.name}-monitoring-task-stopped"
  description = "Preserve ECS stop reason and container exit codes beyond ECS short-lived task history."
  event_pattern = jsonencode({
    source        = ["aws.ecs"]
    "detail-type" = ["ECS Task State Change"]
    detail = {
      clusterArn = [aws_ecs_cluster.this.arn]
      group      = ["service:${aws_ecs_service.monitoring.name}"]
      lastStatus = ["STOPPED"]
    }
  })
}

resource "aws_cloudwatch_log_resource_policy" "monitoring_task_events" {
  policy_name = "${local.name}-monitoring-task-event-delivery"
  policy_document = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = ["events.amazonaws.com", "delivery.logs.amazonaws.com"] }
      Action    = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource  = "${aws_cloudwatch_log_group.monitoring_task_events.arn}:*"
    }]
  })
}

resource "aws_cloudwatch_event_target" "monitoring_task_stopped" {
  rule       = aws_cloudwatch_event_rule.monitoring_task_stopped.name
  target_id  = "MonitoringTaskStopLogs"
  arn        = aws_cloudwatch_log_group.monitoring_task_events.arn
  depends_on = [aws_cloudwatch_log_resource_policy.monitoring_task_events]
}

# Independent CloudWatch signals from structured collector logs, not Grafana.
# Missing heartbeat alarms intentionally fire during shutdown until silenced by
# the approved maintenance workflow. Never disable them automatically.
locals {
  # Shared with the deployed collector and health check. Keep 900 seconds
  # until a cadence change is reviewed together with the plan contract.
  monitoring_collection_seconds = 900

  monitoring_alarm_actions = var.monitoring_alarm_sns_topic_arn == "" ? [] : [var.monitoring_alarm_sns_topic_arn]
  monitoring_signal_filters = {
    cycle = {
      pattern = "{ $.event = \"nova_monitoring_cycle\" }"
      metric  = "CollectorCycle"
    }
    failure = {
      pattern = "{ ($.event = \"nova_monitoring_retry\") || ($.event = \"nova_monitoring_cycle\" && $.status = \"failed\") }"
      metric  = "CollectorFailure"
    }
    partial = {
      pattern = "{ $.event = \"nova_monitoring_cycle\" && $.status = \"degraded\" }"
      metric  = "CollectorDegraded"
    }
    login = {
      pattern = "\"password-auth.invalid\""
      metric  = "GrafanaInvalidPassword"
    }
  }
}

resource "aws_cloudwatch_log_metric_filter" "monitoring_signals" {
  for_each       = local.monitoring_signal_filters
  name           = "${local.name}-${each.key}"
  log_group_name = aws_cloudwatch_log_group.monitoring.name
  pattern        = each.value.pattern

  metric_transformation {
    name      = each.value.metric
    namespace = "NOVA/${local.name}/Monitoring"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "collector_heartbeat_missing" {
  alarm_name          = "${local.name}-collector-heartbeat-missing"
  alarm_description   = "No completed collection cycle in two consecutive 15-minute windows; check ECS and CloudWatch logs."
  namespace           = "NOVA/${local.name}/Monitoring"
  metric_name         = "CollectorCycle"
  statistic           = "Sum"
  period              = local.monitoring_collection_seconds
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = local.monitoring_alarm_actions
  ok_actions          = local.monitoring_alarm_actions

  lifecycle {
    precondition {
      condition     = var.monitoring_alarm_sns_topic_arn == "" || startswith(var.monitoring_alarm_sns_topic_arn, "arn:aws:sns:${var.aws_region}:${data.aws_caller_identity.current.account_id}:")
      error_message = "Monitoring notification topic must belong to the selected account."
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "collector_cycle_failure" {
  alarm_name          = "${local.name}-collector-cycle-failure"
  alarm_description   = "Repeated collector failures; does not imply Grafana is down."
  namespace           = "NOVA/${local.name}/Monitoring"
  metric_name         = "CollectorFailure"
  statistic           = "Sum"
  period              = local.monitoring_collection_seconds
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.monitoring_alarm_actions
  ok_actions          = local.monitoring_alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "grafana_login_failures" {
  alarm_name          = "${local.name}-grafana-invalid-password"
  alarm_description   = "Repeated invalid Grafana passwords; investigate authentication separately from service health."
  namespace           = "NOVA/${local.name}/Monitoring"
  metric_name         = "GrafanaInvalidPassword"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.monitoring_alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "collector_degraded_coverage" {
  alarm_name          = "${local.name}-collector-degraded-coverage"
  alarm_description   = "Coverage degraded in three collection windows; inspect missing/stale counters. Sparse metrics may be expected."
  namespace           = "NOVA/${local.name}/Monitoring"
  metric_name         = "CollectorDegraded"
  statistic           = "Sum"
  period              = local.monitoring_collection_seconds
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  # Informational alarm only until expected sparse-series baselines are reviewed.
}
