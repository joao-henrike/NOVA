# Registration only: the one-shot initializer must never be launched automatically.
variable "monitoring_split_db_init_candidate" {
  description = "Register an isolated fresh-database initializer in the reviewed sandbox; does not run the task."
  type        = bool
  default     = false
}

variable "monitoring_split_db_init_image" {
  description = "Reviewed immutable Docker Hub PostgreSQL 16 image reference for the isolated initializer."
  type        = string
  default     = ""
}

resource "aws_ecs_task_definition" "monitoring_split_db_init" {
  count = var.monitoring_split_db_init_candidate ? 1 : 0

  family                   = "${local.name}-mon-split-db-init"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = try(aws_iam_role.monitoring_split_execution["db-init"].arn, null)
  task_role_arn            = try(aws_iam_role.monitoring_split_task["db-init"].arn, null)

  volume {
    name = "tmp"
  }

  lifecycle {
    precondition {
      condition = (
        var.monitoring_split_identity_candidate &&
        var.monitoring_split_network_candidate &&
        var.monitoring_db_init_verify_rds_tls &&
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id &&
        can(regex("^docker.io/library/postgres@sha256:[0-9a-f]{64}$", var.monitoring_split_db_init_image)) &&
        length(var.rds_ca_bundle_pem) > 0 &&
        length(var.rds_ca_bundle_pem) <= 16384 &&
        can(regex("^[0-9a-f]{64}$", var.rds_ca_bundle_sha256)) &&
        sha256(var.rds_ca_bundle_pem) == var.rds_ca_bundle_sha256
      )
      error_message = "Split DB init requires distinct sandbox, verified CA, isolated identities and a reviewed PostgreSQL digest."
    }
  }

  container_definitions = jsonencode([{
    name                   = "db-init"
    image                  = var.monitoring_split_db_init_image
    essential              = true
    readonlyRootFilesystem = true
    entryPoint             = ["/bin/sh", "-ec"]
    command                = [file("${path.module}/monitoring/split-db-init.sh")]
    mountPoints = [{
      sourceVolume  = "tmp"
      containerPath = "/tmp"
      readOnly      = false
    }]
    environment = [
      { name = "PGHOST", value = aws_db_instance.monitoring.address },
      { name = "PGPORT", value = tostring(aws_db_instance.monitoring.port) },
      { name = "PGDATABASE", value = "postgres" },
      { name = "PGUSER", value = var.monitoring_db_username },
      { name = "NOVA_RDS_CA_BUNDLE", value = var.rds_ca_bundle_pem },
      { name = "NOVA_RDS_CA_SHA256", value = var.rds_ca_bundle_sha256 }
    ]
    secrets = [
      { name = "PGPASSWORD", valueFrom = "${aws_db_instance.monitoring.master_user_secret[0].secret_arn}:password::" },
      { name = "NOVA_GRAFANA_DB_PASSWORD", valueFrom = try(aws_secretsmanager_secret.monitoring_split["grafana-db"].arn, "") },
      { name = "NOVA_ZABBIX_DB_PASSWORD", valueFrom = try(aws_secretsmanager_secret.monitoring_split["zabbix-db"].arn, "") }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.monitoring.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "split-db-init"
      }
    }
  }])

  depends_on = [aws_iam_role_policy.monitoring_split_execution]

  tags = merge(local.global_tags, {
    Component = "monitoring-split-db-init"
  })
}

output "monitoring_split_db_init_task_definition_arn" {
  description = "Registered candidate one-shot definition only; no execution or initialization is implied."
  value       = try(aws_ecs_task_definition.monitoring_split_db_init[0].arn, null)
}
