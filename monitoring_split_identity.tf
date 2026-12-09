# Separate identities and secret metadata for future split tasks. No secret
# versions, credential rotation, task registration or service changes.
variable "monitoring_split_identity_candidate" {
  description = "Prepare isolated monitoring roles and empty secret metadata in a distinct dev sandbox."
  type        = bool
  default     = false
}

locals {
  monitoring_split_secret_keys = toset([
    "grafana-admin",
    "grafana-db",
    "grafana-encryption",
    "zabbix-db",
    "zabbix-api",
    "zabbix-server-tls",
    "zabbix-web-tls",
    "grafana-zabbix-client-tls",
    "grafana-proxy-server-tls",
    "collector-grafana-proxy-client-tls",
    "collector-zabbix-web-client-tls",
    "collector-sender-tls",
  ])
  monitoring_split_secret_access = {
    grafana       = ["grafana-admin", "grafana-db", "grafana-encryption", "grafana-zabbix-client-tls", "grafana-proxy-server-tls"]
    zabbix-server = ["zabbix-db", "zabbix-server-tls"]
    zabbix-web    = ["zabbix-db", "zabbix-web-tls"]
    collector     = ["grafana-admin", "zabbix-api", "grafana-zabbix-client-tls", "collector-sender-tls", "collector-grafana-proxy-client-tls", "collector-zabbix-web-client-tls"]
    db-init       = ["grafana-db", "zabbix-db"]
  }
  monitoring_split_private_images = toset(["grafana", "zabbix-server", "zabbix-web"])
}

data "aws_iam_policy_document" "monitoring_split_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*"]
    }
  }
}

resource "aws_secretsmanager_secret" "monitoring_split" {
  for_each = var.monitoring_split_identity_candidate ? local.monitoring_split_secret_keys : toset([])

  name                    = "${local.name}/monitoring/split/${each.key}"
  description             = "Unseeded isolated monitoring ${each.key} credential"
  recovery_window_in_days = 30

  lifecycle {
    prevent_destroy = true
    precondition {
      condition = (
        var.monitoring_split_network_candidate &&
        var.monitoring_private_discovery_candidate &&
        var.monitoring_readonly_repositories &&
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id
      )
      error_message = "Split identities require the distinct reviewed sandbox network and image repositories."
    }
  }

  tags = merge(local.global_tags, {
    Component = "monitoring-split"
  })
}

resource "aws_iam_role" "monitoring_split_execution" {
  for_each = var.monitoring_split_identity_candidate ? local.monitoring_split_components : toset([])

  name               = "${local.name}-ecs-mon-${each.key}-exec"
  assume_role_policy = data.aws_iam_policy_document.monitoring_split_assume.json

  tags = merge(local.global_tags, {
    Component = "monitoring-${each.key}"
  })
}

resource "aws_iam_role_policy" "monitoring_split_execution" {
  for_each = aws_iam_role.monitoring_split_execution

  name = "${local.name}-mon-${each.key}-exec"
  role = each.value.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Sid    = "WriteOwnLogStreams"
        Effect = "Allow"
        Action = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = [
          "${aws_cloudwatch_log_group.monitoring.arn}:log-stream:split-${each.key}/*"
        ]
      },
      {
        Sid    = "ReadOnlyAssignedSecrets"
        Effect = "Allow"
        Action = ["secretsmanager:GetSecretValue"]
        Resource = concat([
          for key in local.monitoring_split_secret_access[each.key] :
          aws_secretsmanager_secret.monitoring_split[key].arn
        ], each.key == "db-init" ? [aws_db_instance.monitoring.master_user_secret[0].secret_arn] : [])
      }
      ], contains(local.monitoring_split_private_images, each.key) ? [
      {
        Sid      = "AuthenticateECR"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = ["*"]
      },
      {
        Sid      = "PullOwnWrapper"
        Effect   = "Allow"
        Action   = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
        Resource = [try(aws_ecr_repository.monitoring_readonly[each.key].arn, "")]
      }
    ] : [])
  })
}

resource "aws_iam_role" "monitoring_split_task" {
  for_each = var.monitoring_split_identity_candidate ? local.monitoring_split_components : toset([])

  name               = "${local.name}-ecs-mon-${each.key}-task"
  assume_role_policy = data.aws_iam_policy_document.monitoring_split_assume.json

  tags = merge(local.global_tags, {
    Component = "monitoring-${each.key}"
  })
}

# Collector retains the existing reviewed read-only inventory and dashboard policy.
resource "aws_iam_role_policy" "monitoring_split_collector" {
  count = var.monitoring_split_identity_candidate ? 1 : 0

  name   = "${local.name}-mon-collector-read"
  role   = aws_iam_role.monitoring_split_task["collector"].id
  policy = aws_iam_role_policy.ecs_monitoring_metrics.policy
}

# Grafana's CloudWatch datasource uses task credentials, but does not need
# the collector's S3, KMS, ECR or RDS inventory permissions.
resource "aws_iam_role_policy" "monitoring_split_grafana" {
  count = var.monitoring_split_identity_candidate ? 1 : 0

  name = "${local.name}-mon-grafana-read"
  role = aws_iam_role.monitoring_split_task["grafana"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "ReadRegionalMetrics"
      Effect   = "Allow"
      Action   = ["cloudwatch:GetMetricData", "cloudwatch:GetMetricStatistics", "cloudwatch:ListMetrics"]
      Resource = "*"
      Condition = {
        StringEquals = { "aws:RequestedRegion" = var.aws_region }
      }
    }]
  })
}

output "monitoring_split_execution_role_arns" {
  description = "Candidate execution role identities, not assigned to task definitions."
  value       = { for name, role in aws_iam_role.monitoring_split_execution : name => role.arn }
}

output "monitoring_split_task_role_arns" {
  description = "Candidate task role identities, not assigned to task definitions."
  value       = { for name, role in aws_iam_role.monitoring_split_task : name => role.arn }
}
