# Optional policy for the exact new monitoring resources. No alarm actions,
# no alarm/filter deletion, no other target groups and no broad IAM grants.
locals {
  monitoring_signal_alarm_arns = [
    for suffix in ["collector-heartbeat-missing", "collector-cycle-failure", "grafana-invalid-password", "collector-degraded-coverage"] :
    "arn:aws:cloudwatch:${var.aws_region}:${var.expected_account_id}:alarm:${local.name}-${suffix}"
  ]
  monitoring_signal_log_group = "arn:aws:logs:${var.aws_region}:${var.expected_account_id}:log-group:/ecs/${local.name}/monitoring"
}

data "aws_iam_policy_document" "monitoring_signal_delivery" {
  statement {
    sid       = "WriteOnlyNamedMetricAlarmsWithoutActions"
    actions   = ["cloudwatch:PutMetricAlarm"]
    resources = local.monitoring_signal_alarm_arns

    condition {
      test     = "Null"
      variable = "cloudwatch:AlarmActions"
      values   = ["true"]
    }
  }

  statement {
    sid       = "ReadTagsForNamedMetricAlarms"
    actions   = ["cloudwatch:ListTagsForResource"]
    resources = local.monitoring_signal_alarm_arns
  }

  # The root AWS provider supplies default project/environment tags on creation.
  statement {
    sid       = "TagOnlyNamedMetricAlarms"
    actions   = ["cloudwatch:TagResource"]
    resources = local.monitoring_signal_alarm_arns

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "aws:TagKeys"
      values   = ["Project", "Environment", "ManagedBy", "Repository", "Owner", "CostCenter"]
    }

    condition {
      test     = "StringEqualsIfExists"
      variable = "aws:RequestTag/Project"
      values   = [var.project_name]
    }

    condition {
      test     = "StringEqualsIfExists"
      variable = "aws:RequestTag/Environment"
      values   = [var.environment]
    }
  }

  statement {
    sid     = "ManageFiltersOnlyOnMonitoringLogGroup"
    actions = ["logs:DescribeMetricFilters", "logs:PutMetricFilter"]
    resources = [
      local.monitoring_signal_log_group,
      "${local.monitoring_signal_log_group}:*",
    ]
  }

  statement {
    sid       = "ReadMonitoringRuntimeEvidence"
    actions   = ["logs:FilterLogEvents"]
    resources = ["${local.monitoring_signal_log_group}:*"]
  }

  statement {
    sid       = "ModifyOnlyGrafanaTargetGroupAttributes"
    actions   = ["elasticloadbalancing:ModifyTargetGroupAttributes"]
    resources = ["arn:aws:elasticloadbalancing:${var.aws_region}:${var.expected_account_id}:targetgroup/${local.name}-grafana-tg/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.project_name]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Environment"
      values   = [var.environment]
    }
  }
}

resource "aws_iam_role_policy" "monitoring_signal_delivery" {
  count  = var.enable_monitoring_signal_delivery ? 1 : 0
  name   = "nova-development-monitoring-signals"
  role   = aws_iam_role.github_actions_cd.id
  policy = data.aws_iam_policy_document.monitoring_signal_delivery.json

  lifecycle {
    precondition {
      condition     = var.project_name == "cloudstart" && var.environment == "dev" && var.aws_region == "us-east-1" && var.expected_account_id == data.aws_caller_identity.current.account_id
      error_message = "Monitoring signal delivery is restricted to the reviewed development scope."
    }
  }
}
