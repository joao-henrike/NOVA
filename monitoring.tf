resource "aws_security_group" "monitoring" {
  name        = "${local.name}-monitoring-sg"
  description = "Security group for the Zabbix and Grafana monitoring task."
  vpc_id      = aws_vpc.this.id

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-sg"
    Component = "monitoring"
  })
}

resource "aws_security_group" "monitoring_db" {
  name        = "${local.name}-monitoring-db-sg"
  description = "Security group for the private PostgreSQL database used by Zabbix."
  vpc_id      = aws_vpc.this.id

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-db-sg"
    Component = "monitoring"
  })
}

resource "aws_vpc_security_group_ingress_rule" "monitoring_from_alb" {
  count = var.enable_public_alb ? 1 : 0

  security_group_id            = aws_security_group.monitoring.id
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = var.grafana_container_port
  to_port                      = var.grafana_container_port
  ip_protocol                  = "tcp"
  description                  = "Grafana traffic from the public ALB only"
}

resource "aws_vpc_security_group_egress_rule" "monitoring_to_db" {
  security_group_id            = aws_security_group.monitoring.id
  referenced_security_group_id = aws_security_group.monitoring_db.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "Zabbix server to monitoring PostgreSQL"
}

#trivy:ignore:AWS-0104
resource "aws_vpc_security_group_egress_rule" "monitoring_https" {
  security_group_id = aws_security_group.monitoring.id
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "Monitoring outbound HTTPS for external checks and image/runtime dependencies"
}

resource "aws_vpc_security_group_ingress_rule" "monitoring_db_from_monitoring" {
  security_group_id            = aws_security_group.monitoring_db.id
  referenced_security_group_id = aws_security_group.monitoring.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "PostgreSQL access from the monitoring task only"
}


resource "aws_db_subnet_group" "monitoring" {
  name       = "${local.name}-monitoring-db-subnets"
  subnet_ids = [for subnet in aws_subnet.private_db : subnet.id]

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-db-subnets"
    Component = "monitoring"
  })
}

resource "aws_db_instance" "monitoring" {
  identifier = "${local.name}-monitoring-db"

  engine         = "postgres"
  engine_version = var.monitoring_db_engine_version
  instance_class = var.monitoring_db_instance_class

  db_name  = var.monitoring_db_name
  username = var.monitoring_db_username

  manage_master_user_password = true

  allocated_storage     = var.monitoring_db_allocated_storage
  max_allocated_storage = var.monitoring_db_max_allocated_storage
  storage_type          = "gp3"
  storage_encrypted     = true

  multi_az               = var.environment != "dev" && var.monitoring_db_multi_az
  publicly_accessible    = false
  db_subnet_group_name   = aws_db_subnet_group.monitoring.name
  vpc_security_group_ids = [aws_security_group.monitoring_db.id]

  backup_retention_period    = var.environment == "dev" ? var.monitoring_db_backup_retention_period : max(7, var.monitoring_db_backup_retention_period)
  backup_window              = "04:00-05:00"
  maintenance_window         = "sun:05:00-sun:06:00"
  auto_minor_version_upgrade = true
  copy_tags_to_snapshot      = true

  enabled_cloudwatch_logs_exports = var.observability_rds_logs ? ["postgresql", "upgrade"] : []
  depends_on                      = [aws_cloudwatch_log_group.observability]

  lifecycle {
    precondition {
      condition     = var.environment == "dev"
      error_message = "This root is bound to the development backend. Use a separately reviewed non-development root and state before provisioning staging or production."
    }
  }

  deletion_protection = var.environment != "dev" || var.rds_deletion_protection
  skip_final_snapshot = var.environment == "dev"

  final_snapshot_identifier = var.environment != "dev" ? "${local.name}-monitoring-final" : null

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-db"
    Component = "monitoring"
  })
}

resource "aws_secretsmanager_secret" "grafana_admin" {
  name                           = "${local.name}/monitoring/grafana-admin"
  recovery_window_in_days        = 0
  force_overwrite_replica_secret = false

  tags = merge(local.global_tags, {
    Name      = "${local.name}/monitoring/grafana-admin"
    Component = "monitoring"
  })
}

# Keep DB and encryption credentials stable across administrator password changes.
resource "terraform_data" "grafana_storage_keys" {
  input = {
    database_password = var.grafana_independent_storage_initialization ? var.grafana_initial_database_password : sha256("NOVA-GRAFANA-DB:${var.grafana_admin_password == null ? "" : var.grafana_admin_password}")
    encryption_key    = var.grafana_independent_storage_initialization ? var.grafana_initial_encryption_key : sha256("NOVA-GRAFANA-KEY:${var.grafana_admin_password == null ? "" : var.grafana_admin_password}")
  }

  lifecycle {
    ignore_changes = [input]
    precondition {
      condition     = var.grafana_admin_password != null
      error_message = "Set a stable Grafana administrator password before creating monitoring storage."
    }

    precondition {
      condition = !var.grafana_independent_storage_initialization || (
        var.environment == "dev" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id &&
        try(length(var.grafana_initial_database_password) >= 32, false) &&
        try(length(var.grafana_initial_encryption_key) >= 32, false) &&
        var.grafana_initial_database_password != var.grafana_initial_encryption_key &&
        var.grafana_initial_database_password != var.grafana_admin_password &&
        var.grafana_initial_encryption_key != var.grafana_admin_password
      )
      error_message = "Independent storage initialization requires distinct private credentials and a separate sandbox account."
    }
  }
}

# Preserve the new independent Zabbix API password once initialized. Never
# silently switch an initialized deployment back to the legacy derivation.
resource "terraform_data" "zabbix_api_password" {
  count = (
    var.grafana_independent_storage_initialization ||
    var.zabbix_api_password_mode != "disabled"
  ) ? 1 : 0
  input = var.zabbix_initial_api_password

  lifecycle {
    prevent_destroy = true
    ignore_changes  = [input]
    precondition {
      condition = (
        var.environment == "dev" &&
        var.zabbix_api_password_mode != "disabled" &&
        try(length(var.zabbix_initial_api_password) >= 32, false) &&
        var.zabbix_initial_api_password != var.grafana_admin_password &&
        var.zabbix_initial_api_password != var.grafana_initial_database_password &&
        var.zabbix_initial_api_password != var.grafana_initial_encryption_key &&
        (
          var.zabbix_api_password_mode == "fresh" ? (
            can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
            var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id &&
            var.zabbix_legacy_api_password == null
            ) : var.zabbix_api_password_mode == "legacy" ? (
            var.zabbix_legacy_rotation_approved &&
            try(length(var.zabbix_legacy_api_password) >= 12, false) &&
            var.zabbix_legacy_api_password != var.zabbix_initial_api_password
            ) : var.zabbix_api_password_mode == "steady" ? (
            var.zabbix_legacy_api_password == null
          ) : false
        )
      )
      error_message = "Zabbix password setup requires explicit fresh, legacy-migration or steady mode with distinct protected credentials."
    }
  }
}

resource "aws_secretsmanager_secret_version" "grafana_admin" {
  secret_id = aws_secretsmanager_secret.grafana_admin.id
  secret_string = jsonencode(merge(
    {
      password          = var.grafana_admin_password
      database_password = terraform_data.grafana_storage_keys.output.database_password
      encryption_key    = terraform_data.grafana_storage_keys.output.encryption_key
    },
    var.zabbix_api_password_mode != "disabled" ? {
      zabbix_password = terraform_data.zabbix_api_password[0].output
    } : {},
    var.zabbix_api_password_mode == "legacy" ? {
      zabbix_legacy_password = var.zabbix_legacy_api_password
    } : {}
  ))

  lifecycle {
    precondition {
      condition = !var.grafana_independent_storage_initialization || (
        terraform_data.grafana_storage_keys.output.database_password == var.grafana_initial_database_password &&
        terraform_data.grafana_storage_keys.output.encryption_key == var.grafana_initial_encryption_key &&
        try(terraform_data.zabbix_api_password[0].output == var.zabbix_initial_api_password, false)
      )
      error_message = "Existing persisted Grafana keys differ; a reviewed data migration is required, not reinitialization."
    }

    precondition {
      condition = (
        var.zabbix_api_password_mode == "disabled" ||
        try(terraform_data.zabbix_api_password[0].output == var.zabbix_initial_api_password, false)
      )
      error_message = "Persisted Zabbix API credential differs; use an explicit migration, never silently reinitialize it."
    }
  }
}

resource "aws_lb_target_group" "grafana" {
  count = var.enable_public_alb ? 1 : 0

  load_balancing_cross_zone_enabled = "true"

  name        = substr("${local.name}-grafana-tg", 0, 32)
  port        = var.grafana_container_port
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.this.id

  health_check {
    enabled             = true
    healthy_threshold   = 2
    unhealthy_threshold = 3
    timeout             = 5
    interval            = 30
    # Grafana is configured with GF_SERVER_SERVE_FROM_SUB_PATH=true.
    path     = "/grafana/api/health"
    protocol = "HTTP"
    matcher  = "200-299"
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-grafana-tg"
    Component = "monitoring"
  })
}

resource "aws_lb_listener_rule" "grafana" {
  count = var.enable_public_alb ? 1 : 0

  listener_arn = (
    var.acm_certificate_arn == ""
    ? aws_lb_listener.http[0].arn
    : aws_lb_listener.https[0].arn
  )
  priority = 20

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.grafana[0].arn
  }

  condition {
    path_pattern {
      values = ["/grafana", "/grafana/*"]
    }
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-grafana-route"
    Component = "monitoring"
  })
}

resource "aws_iam_role" "ecs_monitoring_task" {
  name               = "${local.name}-ecs-monitoring-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_task_assume_role.json

  tags = merge(local.global_tags, {
    Name      = "${local.name}-ecs-monitoring-task"
    Component = "monitoring"
  })
}

# Read-only metrics via task-role credentials; no long-lived AWS access keys.
resource "aws_iam_role_policy" "ecs_monitoring_metrics" {
  name = "${local.name}-ecs-monitoring-metrics"
  role = aws_iam_role.ecs_monitoring_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadCloudWatchMetricsAndInventory"
        Effect = "Allow"
        Action = [
          "cloudwatch:GetMetricData",
          "cloudwatch:GetMetricStatistics",
          "cloudwatch:ListMetrics",
          "rds:DescribeDBInstances",
          "rds:DescribeDBSnapshots",
          "ec2:DescribeRegions",
          "ec2:DescribeSubnets",
          "ec2:DescribeRouteTables",
          "ec2:DescribeNatGateways",
          "elasticloadbalancing:DescribeTargetHealth"
        ]
        Resource = "*"
        Condition = {
          StringEquals = { "aws:RequestedRegion" = var.aws_region }
        }
      },
      {
        Sid      = "ReadProjectECRImageInventory"
        Effect   = "Allow"
        Action   = ["ecr:DescribeImages"]
        Resource = [aws_ecr_repository.frontend.arn, aws_ecr_repository.backend.arn]
      },
      {
        Sid      = "ReadMonitoringDashboardBundle"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${aws_s3_bucket.monitoring_assets.arn}/${aws_s3_object.monitoring_dashboards.key}"]
      },
      {
        Sid      = "DecryptMonitoringDashboardBundle"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = [aws_kms_key.monitoring_assets.arn]
        Condition = {
          StringEquals = {
            "kms:ViaService"                   = "s3.${var.aws_region}.amazonaws.com"
            "kms:EncryptionContext:aws:s3:arn" = "${aws_s3_bucket.monitoring_assets.arn}/${aws_s3_object.monitoring_dashboards.key}"
          }
        }
      }
    ]
  })
}


# The FinOps sidecar reads telemetry and writes only two private encrypted snapshots.
# It cannot create budgets/estimates or change ECS capacity.
# Only the AWS APIs without resource-level authorization keep Resource="*".
# The read operations that support ARNs are bound to this account, NOVA ECS cluster,
# exact services, optional existing billing-view/monitor/estimate resources.
# Only APIs without resource-level authorization keep Resource="*".
# Readable resources are scoped to the NOVA primary billing view, service set,
# cluster task ARNs, and explicitly configured optional monitor/estimate.
resource "aws_iam_role_policy" "ecs_finops_readonly" {
  #checkov:skip=CKV_AWS_355:Pricing GetProducts, Billing ViewBilling, ECS DescribeTaskDefinition, Fargate ListTasks, and Application Auto Scaling DescribeScalableTargets do not support useful resource-level ARNs; ListTasks is restricted by ecs:cluster, while all other ARNs are scoped below.
  name = "${local.name}-ecs-finops-readonly"
  role = aws_iam_role.ecs_monitoring_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "ReadNOVAPrimaryBillingView"
          Effect   = "Allow"
          Action   = ["ce:GetCostAndUsage", "ce:GetCostForecast", "billing:GetBillingViewData"]
          Resource = "arn:aws:billing::${data.aws_caller_identity.current.account_id}:billingview/primary"
        },
        # CloudTrail confirms this account also evaluates the operation ARN.
        {
          Sid      = "ReadAccountCostExplorerUsage"
          Effect   = "Allow"
          Action   = ["ce:GetCostAndUsage"]
          Resource = "arn:aws:ce:${var.aws_region}:${data.aws_caller_identity.current.account_id}:/GetCostAndUsage"
        },
        {
          Sid      = "ReadAccountCostExplorerForecast"
          Effect   = "Allow"
          Action   = ["ce:GetCostForecast"]
          Resource = "arn:aws:ce:${var.aws_region}:${data.aws_caller_identity.current.account_id}:/GetCostForecast"
        },
        {
          Sid      = "RequiredBillingConsoleReadDependency"
          Effect   = "Allow"
          Action   = ["aws-portal:ViewBilling"]
          Resource = "*"
        },
        {
          Sid      = "ReadFinOpsWorker"
          Effect   = "Allow"
          Action   = ["s3:GetObject"]
          Resource = "${aws_s3_bucket.monitoring_assets.arn}/finops/worker.py"
        },
        {
          Sid      = "DecryptFinOpsWorker"
          Effect   = "Allow"
          Action   = ["kms:Decrypt"]
          Resource = aws_kms_key.monitoring_assets.arn
          Condition = {
            StringEquals = {
              "kms:ViaService"                   = "s3.${var.aws_region}.amazonaws.com"
              "kms:EncryptionContext:aws:s3:arn" = "${aws_s3_bucket.monitoring_assets.arn}/finops/worker.py"
            }
          }
        },
        {
          Sid      = "ReadFinOpsRenderer"
          Effect   = "Allow"
          Action   = ["s3:GetObject"]
          Resource = "${aws_s3_bucket.monitoring_assets.arn}/finops/renderer.py"
        },
        {
          Sid      = "DecryptFinOpsRenderer"
          Effect   = "Allow"
          Action   = ["kms:Decrypt"]
          Resource = aws_kms_key.monitoring_assets.arn
          Condition = {
            StringEquals = {
              "kms:ViaService"                   = "s3.${var.aws_region}.amazonaws.com"
              "kms:EncryptionContext:aws:s3:arn" = "${aws_s3_bucket.monitoring_assets.arn}/finops/renderer.py"
            }
          }
        },
        {
          Sid    = "WriteOnlyPrivateFinOpsSnapshots"
          Effect = "Allow"
          Action = ["s3:PutObject"]
          Resource = [
            "${aws_s3_bucket.monitoring_assets.arn}/finops/latest-billing.json",
            "${aws_s3_bucket.monitoring_assets.arn}/finops/latest-operational.json",
            "${aws_s3_bucket.monitoring_assets.arn}/finops/live-report.html"
          ]
          Condition = {
            StringEquals = {
              "s3:x-amz-server-side-encryption"                = "aws:kms"
              "s3:x-amz-server-side-encryption-aws-kms-key-id" = aws_kms_key.monitoring_assets.arn
            }
          }
        },
        {
          Sid      = "EncryptOnlyPrivateFinOpsSnapshots"
          Effect   = "Allow"
          Action   = ["kms:GenerateDataKey"]
          Resource = aws_kms_key.monitoring_assets.arn
          Condition = {
            StringEquals = {
              "kms:ViaService" = "s3.${var.aws_region}.amazonaws.com"
              "kms:EncryptionContext:aws:s3:arn" = [
                "${aws_s3_bucket.monitoring_assets.arn}/finops/latest-billing.json",
                "${aws_s3_bucket.monitoring_assets.arn}/finops/latest-operational.json",
                "${aws_s3_bucket.monitoring_assets.arn}/finops/live-report.html"
              ]
            }
          }
        },
        {
          Sid      = "ReadPublicOnDemandPriceList"
          Effect   = "Allow"
          Action   = ["pricing:GetProducts"]
          Resource = "*"
          Condition = {
            StringEquals = { "aws:RequestedRegion" = "us-east-1" }
          }
        },
        {
          Sid      = "ListTasksOnlyInNOVACluster"
          Effect   = "Allow"
          Action   = ["ecs:ListTasks"]
          Resource = "*"
          Condition = {
            ArnEquals    = { "ecs:cluster" = aws_ecs_cluster.this.arn }
            StringEquals = { "aws:RequestedRegion" = var.aws_region }
          }
        },
        {
          Sid    = "DescribeNOVAApplicationServices"
          Effect = "Allow"
          Action = ["ecs:DescribeServices"]
          Resource = [
            "arn:aws:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:service/${aws_ecs_cluster.this.name}/${local.name}-frontend",
            "arn:aws:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:service/${aws_ecs_cluster.this.name}/${local.name}-backend",
            "arn:aws:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:service/${aws_ecs_cluster.this.name}/${local.name}-monitoring"
          ]
          Condition = {
            ArnEquals    = { "ecs:cluster" = aws_ecs_cluster.this.arn }
            StringEquals = { "aws:RequestedRegion" = var.aws_region }
          }
        },
        {
          Sid    = "DescribeTasksOnlyInNOVACluster"
          Effect = "Allow"
          Action = ["ecs:DescribeTasks"]
          Resource = [
            "arn:aws:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:task/${aws_ecs_cluster.this.name}/*"
          ]
          Condition = {
            ArnEquals    = { "ecs:cluster" = aws_ecs_cluster.this.arn }
            StringEquals = { "aws:RequestedRegion" = var.aws_region }
          }
        },
        {
          Sid      = "ReadTaskDefinitionMetadata"
          Effect   = "Allow"
          Action   = ["ecs:DescribeTaskDefinition"]
          Resource = "*"
          Condition = {
            StringEquals = { "aws:RequestedRegion" = var.aws_region }
          }
        },
        {
          Sid      = "ReadScalableTargetMinimums"
          Effect   = "Allow"
          Action   = ["application-autoscaling:DescribeScalableTargets"]
          Resource = "*"
        }
      ],
      var.finops_calculator_estimate_id != "" ? [
        {
          Sid      = "ReadOnlyConfiguredCalculatorEstimate"
          Effect   = "Allow"
          Action   = ["bcm-pricing-calculator:GetWorkloadEstimate"]
          Resource = "arn:aws:bcm-pricing-calculator::${data.aws_caller_identity.current.account_id}:workload-estimate/${var.finops_calculator_estimate_id}"
          Condition = {
            StringEquals = { "aws:RequestedRegion" = "us-east-1" }
          }
        }
      ] : [],
      var.finops_cost_anomaly_monitor_arn != "" ? [
        {
          Sid      = "ReadOnlyConfiguredCostAnomalyMonitor"
          Effect   = "Allow"
          Action   = ["ce:GetAnomalies"]
          Resource = var.finops_cost_anomaly_monitor_arn
        }
      ] : []
    )
  })
}

# Keep the full dashboard catalog outside the ECS task-definition size limit.
locals {
  nova_original_dashboards_json = jsonencode([
    for dashboard in jsondecode(file("${path.module}/monitoring/grafana/manifest.json")).dashboards :
    jsondecode(file("${path.module}/monitoring/grafana/${dashboard.path}"))
  ])
}

resource "aws_s3_bucket" "monitoring_assets" {
  bucket_prefix = "${substr(local.name, 0, 22)}-mon-"
  # Private dashboard assets and reconstructible encrypted FinOps snapshots.
  force_destroy = true
  tags          = merge(local.global_tags, { Component = "monitoring" })
}

resource "aws_s3_bucket_versioning" "monitoring_assets" {
  bucket = aws_s3_bucket.monitoring_assets.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "monitoring_assets" {
  bucket     = aws_s3_bucket.monitoring_assets.id
  depends_on = [aws_s3_bucket_versioning.monitoring_assets]

  rule {
    id     = "expire-obsolete-dashboard-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_s3_bucket_public_access_block" "monitoring_assets" {
  bucket                  = aws_s3_bucket.monitoring_assets.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_kms_key" "monitoring_assets" {
  description             = "Encrypt Git-managed NOVA dashboard catalog"
  enable_key_rotation     = true
  deletion_window_in_days = 30

  # Enable account IAM delegation; the collector's identity policy grants only
  # Decrypt via S3 for the exact dashboard object, not unrestricted key access.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "EnableAccountIAM"
      Effect    = "Allow"
      Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
      Action    = "kms:*"
      Resource  = "*"
    }]
  })
  tags = merge(local.global_tags, { Component = "monitoring" })
}

resource "aws_s3_bucket_server_side_encryption_configuration" "monitoring_assets" {
  bucket = aws_s3_bucket.monitoring_assets.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.monitoring_assets.arn
    }
  }
}

resource "aws_s3_object" "monitoring_dashboards" {
  bucket       = aws_s3_bucket.monitoring_assets.id
  key          = "dashboards.json"
  content      = local.nova_original_dashboards_json
  content_type = "application/json"
  source_hash  = sha256(local.nova_original_dashboards_json)
  depends_on   = [aws_s3_bucket_public_access_block.monitoring_assets, aws_s3_bucket_server_side_encryption_configuration.monitoring_assets, aws_s3_bucket_versioning.monitoring_assets]
}

# Keep the worker source outside the ECS registration payload; verify its digest at startup.
resource "aws_s3_object" "finops_worker" {
  bucket                 = aws_s3_bucket.monitoring_assets.id
  key                    = "finops/worker.py"
  content                = file("${path.module}/finops/cluster_worker.py")
  content_type           = "text/x-python"
  source_hash            = filesha256("${path.module}/finops/cluster_worker.py")
  server_side_encryption = "aws:kms"
  kms_key_id             = aws_kms_key.monitoring_assets.arn
  depends_on             = [aws_s3_bucket_public_access_block.monitoring_assets, aws_s3_bucket_server_side_encryption_configuration.monitoring_assets, aws_s3_bucket_versioning.monitoring_assets]
}

resource "aws_s3_object" "finops_renderer" {
  bucket                 = aws_s3_bucket.monitoring_assets.id
  key                    = "finops/renderer.py"
  content                = file("${path.module}/finops/ecs_report.py")
  content_type           = "text/x-python"
  source_hash            = filesha256("${path.module}/finops/ecs_report.py")
  server_side_encryption = "aws:kms"
  kms_key_id             = aws_kms_key.monitoring_assets.arn
  depends_on             = [aws_s3_bucket_public_access_block.monitoring_assets, aws_s3_bucket_server_side_encryption_configuration.monitoring_assets, aws_s3_bucket_versioning.monitoring_assets]
}

# Candidate mount paths match the isolated Docker runtime test and wrapper images.
locals {
  monitoring_readonly_mounts = {
    zabbix-server = {
      etc     = "/etc/zabbix"
      runtime = "/run/zabbix"
      tmp     = "/tmp"
      data    = "/var/lib/zabbix"
    }
    zabbix-web = {
      etc          = "/etc/zabbix"
      nginx-etc    = "/etc/nginx"
      tls          = "/etc/ssl/nginx"
      nginx-data   = "/var/lib/nginx"
      php-sessions = "/var/lib/php/session"
      runtime      = "/run"
      tmp          = "/tmp"
    }
    grafana = {
      data = "/var/lib/grafana"
      tmp  = "/tmp"
    }
  }
  monitoring_readonly_volumes = merge([
    for container, paths in local.monitoring_readonly_mounts : {
      for name, path in paths : "${container}-${name}" => path
    }
  ]...)
}

resource "aws_ecs_task_definition" "monitoring" {
  family                   = "${local.name}-monitoring"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.monitoring_task_cpu
  memory                   = var.monitoring_task_memory
  execution_role_arn       = aws_iam_role.ecs_monitoring_execution.arn
  task_role_arn            = aws_iam_role.ecs_monitoring_task.arn

  volume {
    name = "grafana-db-init-tmp"
  }

  volume {
    name = "monitoring-bootstrap-tmp"
  }

  volume {
    name = "finops-collector-tmp"
  }

  dynamic "volume" {
    for_each = var.monitoring_clients_verify_rds_tls ? [1] : []
    content {
      name = "monitoring-rds-trust"
    }
  }

  dynamic "volume" {
    for_each = var.monitoring_readonly_candidate ? local.monitoring_readonly_volumes : {}
    content {
      name = volume.key
    }
  }

  lifecycle {
    precondition {
      condition = !var.monitoring_clients_verify_rds_tls || (
        var.monitoring_db_init_verify_rds_tls &&
        var.monitoring_readonly_candidate
      )
      error_message = "Monitoring client TLS requires verified database initialization and reviewed read-only sandbox images."
    }

    precondition {
      condition = !var.monitoring_db_init_verify_rds_tls || (
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id &&
        length(var.rds_ca_bundle_pem) > 0 &&
        length(var.rds_ca_bundle_pem) <= 16384 &&
        can(regex("^[0-9a-f]{64}$", var.rds_ca_bundle_sha256)) &&
        sha256(var.rds_ca_bundle_pem) == var.rds_ca_bundle_sha256
      )
      error_message = "Monitoring database init TLS requires a distinct dev sandbox and reviewed regional CA bundle."
    }

    precondition {
      condition = !var.monitoring_readonly_candidate || (
        var.environment == "dev" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id &&
        var.monitoring_readonly_repositories &&
        alltrue([
          for component, image in {
            zabbix-server = var.zabbix_server_image
            zabbix-web    = var.zabbix_web_image
            grafana       = var.grafana_image
          } :
          startswith(image, try("${aws_ecr_repository.monitoring_readonly[component].repository_url}@", "INVALID@")) &&
          can(regex("@sha256:[0-9a-f]{64}$", image))
        ])
      )
      error_message = "Read-only candidate requires a distinct protected account ID, dev sandbox and reviewed same-account ECR wrapper image digests."
    }

    precondition {
      condition     = var.zabbix_api_password_mode != "disabled"
      error_message = "Monitoring task deployment requires an explicit independent Zabbix API credential mode; disabled legacy derivation is no longer supported."
    }
  }

  container_definitions = jsonencode([
    {
      name      = "zabbix-server"
      image     = var.zabbix_server_image
      essential = true
      cpu       = 512
      memory    = 1024

      readonlyRootFilesystem = var.monitoring_readonly_candidate
      mountPoints = concat(var.monitoring_readonly_candidate ? [
        for name, path in local.monitoring_readonly_mounts["zabbix-server"] : {
          sourceVolume  = "zabbix-server-${name}"
          containerPath = path
          readOnly      = false
        }
        ] : [], var.monitoring_clients_verify_rds_tls ? [{
          sourceVolume  = "monitoring-rds-trust"
          containerPath = "/nova-rds-trust"
          readOnly      = true
      }] : [])

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "zabbix-server"
        }
      }

      portMappings = [
        {
          name          = "zabbix-server"
          containerPort = 10051
          hostPort      = 10051
          protocol      = "tcp"
        }
      ]

      environment = concat([
        {
          name  = "DB_SERVER_HOST"
          value = aws_db_instance.monitoring.address
        },
        {
          name  = "DB_SERVER_PORT"
          value = tostring(aws_db_instance.monitoring.port)
        },
        {
          name  = "POSTGRES_DB"
          value = var.monitoring_db_name
        },
        {
          name  = "POSTGRES_USER"
          value = var.monitoring_db_username
        },
        {
          name  = "ZBX_SERVER_NAME"
          value = "${local.name}-zabbix"
        }
        ], var.monitoring_clients_verify_rds_tls ? [
        { name = "PGSSLMODE", value = "verify-full" },
        { name = "PGSSLROOTCERT", value = "/nova-rds-trust/rds-ca.pem" },
        { name = "ZBX_DBTLSCONNECT", value = "verify_full" },
        { name = "ZBX_DBTLSCAFILE", value = "/nova-rds-trust/rds-ca.pem" }
      ] : [])

      dependsOn = var.monitoring_clients_verify_rds_tls ? [{
        containerName = "grafana-db-init"
        condition     = "SUCCESS"
      }] : []

      secrets = [
        {
          name      = "POSTGRES_PASSWORD"
          valueFrom = "${aws_db_instance.monitoring.master_user_secret[0].secret_arn}:password::"
        }
      ]
    },
    {
      name      = "zabbix-web"
      image     = var.zabbix_web_image
      essential = true
      cpu       = 256
      memory    = 512

      readonlyRootFilesystem = var.monitoring_readonly_candidate
      mountPoints = concat(var.monitoring_readonly_candidate ? [
        for name, path in local.monitoring_readonly_mounts["zabbix-web"] : {
          sourceVolume  = "zabbix-web-${name}"
          containerPath = path
          readOnly      = false
        }
        ] : [], var.monitoring_clients_verify_rds_tls ? [{
          sourceVolume  = "monitoring-rds-trust"
          containerPath = "/nova-rds-trust"
          readOnly      = true
      }] : [])

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "zabbix-web"
        }
      }

      portMappings = [
        {
          name          = "zabbix-web"
          containerPort = 8080
          hostPort      = 8080
          protocol      = "tcp"
        }
      ]

      environment = concat([
        {
          name  = "ZBX_SERVER_HOST"
          value = "127.0.0.1"
        },
        {
          name  = "DB_SERVER_HOST"
          value = aws_db_instance.monitoring.address
        },
        {
          name  = "DB_SERVER_PORT"
          value = tostring(aws_db_instance.monitoring.port)
        },
        {
          name  = "POSTGRES_DB"
          value = var.monitoring_db_name
        },
        {
          name  = "POSTGRES_USER"
          value = var.monitoring_db_username
        },
        {
          name  = "PHP_TZ"
          value = var.monitoring_timezone
        },
        {
          name  = "ZBX_SERVER_NAME"
          value = "${local.name}-zabbix"
        }
        ], var.monitoring_clients_verify_rds_tls ? [
        { name = "PGSSLMODE", value = "verify-full" },
        { name = "PGSSLROOTCERT", value = "/nova-rds-trust/rds-ca.pem" },
        { name = "ZBX_DB_ENCRYPTION", value = "true" },
        { name = "ZBX_DB_VERIFY_HOST", value = "true" },
        { name = "ZBX_DB_CA_FILE", value = "/nova-rds-trust/rds-ca.pem" }
      ] : [])

      dependsOn = var.monitoring_clients_verify_rds_tls ? [{
        containerName = "grafana-db-init"
        condition     = "SUCCESS"
      }] : []

      secrets = [
        {
          name      = "POSTGRES_PASSWORD"
          valueFrom = "${aws_db_instance.monitoring.master_user_secret[0].secret_arn}:password::"
        }
      ]

      healthCheck = {
        command = [
          "CMD-SHELL",
          "wget -q -O - http://127.0.0.1:8080/ >/dev/null || exit 1"
        ]
        interval    = 30
        timeout     = 5
        retries     = 5
        startPeriod = 30
      }
    },
    {
      name      = "grafana-db-init"
      image     = "postgres:16-alpine"
      essential = false
      cpu       = 0
      memory    = 128

      readonlyRootFilesystem = true
      mountPoints = concat([{
        sourceVolume  = "grafana-db-init-tmp"
        containerPath = "/tmp"
        readOnly      = false
        }], var.monitoring_clients_verify_rds_tls ? [{
        sourceVolume  = "monitoring-rds-trust"
        containerPath = "/nova-rds-trust"
        readOnly      = false
      }] : [])

      entryPoint = ["/bin/sh", "-ec"]
      command = [<<-SCRIPT
        export PGSSLMODE=require PSQL_HISTORY=/dev/null
        if [ "$NOVA_MONITORING_DB_VERIFY_TLS" = "true" ]; then
          umask 077
          printf '%s' "$NOVA_RDS_CA_BUNDLE" > /tmp/nova-monitoring-rds-ca.pem
          actual_sha=$(sha256sum /tmp/nova-monitoring-rds-ca.pem | cut -d ' ' -f 1)
          if [ "$actual_sha" != "$NOVA_RDS_CA_SHA256" ]; then
            echo "NOVA monitoring RDS CA integrity check failed" >&2
            exit 1
          fi
          export PGSSLMODE=verify-full PGSSLROOTCERT=/tmp/nova-monitoring-rds-ca.pem
        fi
        for i in $(seq 1 60); do
          if psql -X -Atqc 'SELECT 1' >/dev/null 2>&1; then break; fi
          sleep 5
        done
        psql -X -v ON_ERROR_STOP=1 <<'SQL'
        \getenv grafana_password GRAFANA_DB_PASSWORD
        SELECT 'CREATE ROLE nova_grafana LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nova_grafana') \gexec
        SELECT format('ALTER ROLE nova_grafana PASSWORD %L', :'grafana_password') \gexec
        GRANT nova_grafana TO CURRENT_USER WITH SET TRUE;
        SELECT 'CREATE DATABASE nova_grafana OWNER nova_grafana' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'nova_grafana') \gexec
        REVOKE CONNECT ON DATABASE nova_grafana FROM PUBLIC;
        SQL
        if [ "$NOVA_MONITORING_CLIENTS_VERIFY_TLS" = "true" ]; then
          test "$PGSSLMODE" = verify-full
          cp "$PGSSLROOTCERT" /nova-rds-trust/rds-ca.pem
          chmod 0444 /nova-rds-trust/rds-ca.pem
        fi
        echo "NOVA Grafana PostgreSQL initialized"
      SCRIPT
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "grafana-db-init"
        }
      }
      environment = concat([
        { name = "PGHOST", value = aws_db_instance.monitoring.address },
        { name = "PGPORT", value = tostring(aws_db_instance.monitoring.port) },
        { name = "PGDATABASE", value = var.monitoring_db_name },
        { name = "PGUSER", value = var.monitoring_db_username },
        { name = "NOVA_MONITORING_DB_VERIFY_TLS", value = tostring(var.monitoring_db_init_verify_rds_tls) },
        { name = "NOVA_MONITORING_CLIENTS_VERIFY_TLS", value = tostring(var.monitoring_clients_verify_rds_tls) }
        ], var.monitoring_db_init_verify_rds_tls ? [
        { name = "NOVA_RDS_CA_BUNDLE", value = var.rds_ca_bundle_pem },
        { name = "NOVA_RDS_CA_SHA256", value = var.rds_ca_bundle_sha256 }
      ] : [])
      secrets = [
        { name = "PGPASSWORD", valueFrom = "${aws_db_instance.monitoring.master_user_secret[0].secret_arn}:password::" },
        { name = "GRAFANA_DB_PASSWORD", valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:database_password::" }
      ]
    },
    {
      name      = "grafana"
      image     = var.grafana_image
      essential = true
      cpu       = 256
      memory    = 1024

      readonlyRootFilesystem = var.monitoring_readonly_candidate
      mountPoints = concat(var.monitoring_readonly_candidate ? [
        for name, path in local.monitoring_readonly_mounts["grafana"] : {
          sourceVolume  = "grafana-${name}"
          containerPath = path
          readOnly      = false
        }
        ] : [], var.monitoring_clients_verify_rds_tls ? [{
          sourceVolume  = "monitoring-rds-trust"
          containerPath = "/nova-rds-trust"
          readOnly      = true
      }] : [])

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "grafana"
        }
      }

      portMappings = [
        {
          name          = "grafana"
          containerPort = var.grafana_container_port
          hostPort      = var.grafana_container_port
          protocol      = "tcp"
        }
      ]

      environment = concat([
        { name = "GF_LOG_MODE", value = "console" },
        { name = "GF_DATABASE_TYPE", value = "postgres" },
        { name = "GF_DATABASE_HOST", value = "${aws_db_instance.monitoring.address}:5432" },
        { name = "GF_DATABASE_NAME", value = "nova_grafana" },
        { name = "GF_DATABASE_USER", value = "nova_grafana" },
        { name = "GF_DATABASE_SSL_MODE", value = var.monitoring_clients_verify_rds_tls ? "verify-full" : "require" },
        { name = "GF_DATABASE_MAX_OPEN_CONN", value = "15" },
        { name = "GF_DATABASE_MAX_IDLE_CONN", value = "5" },
        {
          name  = "GF_SERVER_ROOT_URL"
          value = var.acm_certificate_arn != "" ? "https://${var.alb_domain_name}/grafana/" : "%(protocol)s://%(domain)s/grafana/"
        },
        {
          name  = "GF_SECURITY_COOKIE_SECURE"
          value = tostring(var.acm_certificate_arn != "")
        },
        {
          name  = "GF_SERVER_SERVE_FROM_SUB_PATH"
          value = "true"
        },
        {
          name  = "GF_PLUGINS_PREINSTALL"
          value = var.grafana_zabbix_plugin
        },
        {
          name  = "GF_USERS_ALLOW_SIGN_UP"
          value = "false"
        }
        ], var.monitoring_clients_verify_rds_tls ? [
        { name = "GF_DATABASE_CA_CERT_PATH", value = "/nova-rds-trust/rds-ca.pem" }
      ] : [])

      secrets = [
        {
          name      = "GF_SECURITY_ADMIN_PASSWORD"
          valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:password::"
        },
        { name = "GF_DATABASE_PASSWORD", valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:database_password::" },
        { name = "GF_SECURITY_SECRET_KEY", valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:encryption_key::" }
      ]

      dependsOn = [
        {
          containerName = "grafana-db-init"
          condition     = "SUCCESS"
        }
      ]

      healthCheck = {
        command = [
          "CMD-SHELL",
          "wget -q -O - http://127.0.0.1:${var.grafana_container_port}/grafana/api/health >/dev/null || exit 1"
        ]
        interval    = 30
        timeout     = 5
        retries     = 5
        startPeriod = 30
      }
    },
    {
      # One idempotent sidecar handles both Zabbix configuration and Grafana
      # dashboards. A failed collector must not stop the Grafana interface.
      name      = "monitoring-bootstrap"
      image     = "python:3.12-alpine"
      essential = false
      cpu       = 0
      memory    = 512

      readonlyRootFilesystem = true
      mountPoints = [{
        sourceVolume  = "monitoring-bootstrap-tmp"
        containerPath = "/tmp"
        readOnly      = false
      }]

      restartPolicy = {
        enabled              = true
        restartAttemptPeriod = 60
      }

      entryPoint = ["/bin/sh", "-ec"]
      command = [
        "printf '%s' \"$MONITOR_BOOTSTRAP_SCRIPT_GZIP_B64\" | base64 -d | gzip -dc > /tmp/bootstrap.py && (until python -u /tmp/bootstrap.py; do sleep 30; done) && rm -f /tmp/nova-monitoring-ready && printf '%s' \"$NOVA_COLLECTOR_SCRIPT_B64\" | base64 -d | gzip -dc > /tmp/nova_collector.py && exec python -u /tmp/nova_collector.py"
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "monitoring-bootstrap"
        }
      }

      environment = [
        { name = "PYTHONDONTWRITEBYTECODE", value = "1" },
        { name = "MONITOR_BOOTSTRAP_SCRIPT_GZIP_B64", value = base64gzip(file("${path.module}/monitoring/bootstrap.py")) },
        { name = "NOVA_COLLECTOR_SCRIPT_B64", value = base64gzip(file("${path.module}/monitoring/collector.py")) },
        { name = "NOVA_RESOURCE_VARS", value = jsonencode(local.nova_zabbix_resource_vars) },
        { name = "NOVA_DASHBOARD_BUCKET", value = aws_s3_bucket.monitoring_assets.id },
        { name = "NOVA_DASHBOARD_SHA256", value = aws_s3_object.monitoring_dashboards.source_hash },
        { name = "NOVA_COLLECTION_SECONDS", value = tostring(local.monitoring_collection_seconds) },
        { name = "GRAFANA_URL", value = "http://127.0.0.1:${var.grafana_container_port}/grafana" },
        { name = "ZABBIX_URL", value = "http://127.0.0.1:8080/api_jsonrpc.php" },
        { name = "ZABBIX_WEB_CHECK_URL", value = "http://127.0.0.1:8080/" },
        { name = "NOVA_FRONTEND_CHECK_URL", value = local.frontend_public_health_url },
        { name = "GRAFANA_HEALTH_CHECK_URL", value = "http://127.0.0.1:${var.grafana_container_port}/grafana/api/health" },
        { name = "MONITOR_CLOUDWATCH", value = "true" },
        { name = "AWS_REGION", value = var.aws_region },
        { name = "NOVA_CLUSTER", value = aws_ecs_cluster.this.name },
        { name = "NOVA_APPLICATION_DB", value = aws_db_instance.this.identifier },
        { name = "NOVA_MONITORING_DB", value = aws_db_instance.monitoring.identifier },
        { name = "ZABBIX_PASSWORD_MODE", value = var.zabbix_api_password_mode }
      ]

      secrets = concat(
        [{
          name      = "GRAFANA_PASSWORD"
          valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:password::"
        }],
        var.zabbix_api_password_mode != "disabled" ? [{
          name      = "ZABBIX_PASSWORD"
          valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:zabbix_password::"
        }] : [],
        var.zabbix_api_password_mode == "legacy" ? [{
          name      = "ZABBIX_LEGACY_PASSWORD"
          valueFrom = "${aws_secretsmanager_secret.grafana_admin.arn}:zabbix_legacy_password::"
        }] : []
      )

      dependsOn = [
        { containerName = "zabbix-web", condition = "HEALTHY" },
        { containerName = "grafana", condition = "HEALTHY" }
      ]

      healthCheck = {
        command     = ["CMD-SHELL", "test -f /tmp/nova-monitoring-ready && test $(( $(date +%s) - $(cat /tmp/nova-monitoring-ready) )) -lt ${local.monitoring_collection_seconds * 2}"]
        interval    = 30
        timeout     = 5
        retries     = 3
        startPeriod = 300
      }
    },
    {
      # FinOps reads AWS telemetry and writes two encrypted report objects only. The Lambda Python base image ships
      # boto3; ECS overrides its Lambda entrypoint and uses it as a Python runtime.
      name      = "finops-collector"
      image     = "public.ecr.aws/lambda/python:3.12"
      essential = false
      cpu       = 0
      memory    = 512

      readonlyRootFilesystem = true
      mountPoints = [{
        sourceVolume  = "finops-collector-tmp"
        containerPath = "/tmp"
        readOnly      = false
      }]

      restartPolicy = {
        enabled              = true
        restartAttemptPeriod = 60
      }

      entryPoint = ["/var/lang/bin/python3.12", "-c"]
      command = [
        file("${path.module}/finops/worker_loader.py")
      ]

      environment = [
        { name = "PYTHONDONTWRITEBYTECODE", value = "1" },
        { name = "NOVA_FINOPS_WORKER_KEY", value = aws_s3_object.finops_worker.key },
        { name = "NOVA_FINOPS_WORKER_SHA256", value = filesha256("${path.module}/finops/cluster_worker.py") },
        { name = "NOVA_FINOPS_RENDERER_KEY", value = aws_s3_object.finops_renderer.key },
        { name = "NOVA_FINOPS_RENDERER_SHA256", value = filesha256("${path.module}/finops/ecs_report.py") },
        { name = "NOVA_FINOPS_REGION", value = var.aws_region },
        { name = "NOVA_FINOPS_REPORT_BUCKET", value = aws_s3_bucket.monitoring_assets.id },
        { name = "NOVA_FINOPS_REPORT_KMS_ARN", value = aws_kms_key.monitoring_assets.arn },
        { name = "NOVA_FINOPS_ACCOUNT_ID", value = data.aws_caller_identity.current.account_id },
        { name = "NOVA_FINOPS_CLUSTER", value = aws_ecs_cluster.this.name },
        { name = "NOVA_FINOPS_PROJECT", value = var.project_name },
        { name = "NOVA_FINOPS_ENVIRONMENT", value = var.environment },
        { name = "NOVA_FINOPS_RESOURCE_PREFIX", value = local.name },
        { name = "NOVA_FINOPS_COLLECTION_SECONDS", value = tostring(var.finops_collection_interval_seconds) },
        { name = "NOVA_FINOPS_BILLING_SECONDS", value = "3600" },
        { name = "NOVA_FINOPS_MONTHLY_BUDGET_USD", value = tostring(var.finops_monthly_budget_usd) },
        { name = "NOVA_FINOPS_CALCULATOR_ESTIMATE_ID", value = var.finops_calculator_estimate_id },
        { name = "NOVA_FINOPS_COST_ANOMALY_MONITOR_ARN", value = var.finops_cost_anomaly_monitor_arn },
        { name = "NOVA_FINOPS_APP_DB_ID", value = aws_db_instance.this.identifier },
        { name = "NOVA_FINOPS_MONITORING_DB_ID", value = aws_db_instance.monitoring.identifier },
        { name = "NOVA_FINOPS_ZABBIX_SENDER", value = "127.0.0.1" }
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.finops.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "finops-collector"
        }
      }

      dependsOn = [
        { containerName = "monitoring-bootstrap", condition = "HEALTHY" }
      ]

      healthCheck = {
        command     = ["CMD-SHELL", "test -f /tmp/nova-finops-ready && test $(( $(date +%s) - $(stat -c %Y /tmp/nova-finops-ready) )) -lt ${var.finops_collection_interval_seconds * 2}"]
        interval    = 60
        timeout     = 10
        retries     = 3
        startPeriod = 300
      }
    }
  ])

  depends_on = [
    aws_secretsmanager_secret_version.grafana_admin,
    aws_iam_role_policy.ecs_finops_readonly,
    aws_s3_object.finops_worker,
    aws_s3_object.finops_renderer,
    aws_cloudwatch_log_group.finops
  ]

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-task"
    Component = "monitoring"
  })
}

resource "aws_ecs_service" "monitoring" {
  name            = "${local.name}-monitoring"
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.monitoring.arn
  desired_count   = var.monitoring_desired_count
  launch_type     = "FARGATE"

  # Zabbix is a singleton; do not run two collectors/servers during deployment.
  # ECS AZ rebalancing requires maximumPercent > 100, incompatible with this policy.
  availability_zone_rebalancing      = "DISABLED"
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  health_check_grace_period_seconds  = 600

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = [for subnet in aws_subnet.private_app : subnet.id]
    security_groups  = [aws_security_group.monitoring.id]
    assign_public_ip = false
  }

  dynamic "load_balancer" {
    for_each = var.enable_public_alb ? [1] : []

    content {
      target_group_arn = aws_lb_target_group.grafana[0].arn
      container_name   = "grafana"
      container_port   = var.grafana_container_port
    }
  }

  lifecycle {
    # Keep operator stop/start state across Terraform plans; service/task definitions remain Terraform-managed.
    ignore_changes = [desired_count]
  }


  depends_on = [
    aws_iam_role_policy.ecs_monitoring_execution,
    aws_iam_role_policy.ecs_monitoring_metrics,
    aws_iam_role_policy.ecs_finops_readonly,
    aws_cloudwatch_log_group.finops,
    aws_secretsmanager_secret_version.grafana_admin,
  ]

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring"
    Component = "monitoring"
  })
}
