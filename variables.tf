variable "project_name" {
  description = "Short project identifier used in resource names and tags."
  type        = string
  default     = "cloudstart"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,24}[a-z0-9]$", var.project_name))
    error_message = "project_name must be 3-26 characters, lowercase, and contain only letters, numbers, and hyphens."
  }
}

variable "environment" {
  description = "Deployment environment."
  type        = string
  default     = "dev"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: dev, staging, prod."
  }
}

variable "aws_region" {
  description = "AWS region where the MVP infrastructure will be deployed."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = can(regex("^[a-z]{2}(?:-gov)?-[a-z]+-\\d$", var.aws_region))
    error_message = "aws_region must look like a valid AWS region identifier, for example us-east-1."
  }
}

variable "availability_zone_count" {
  description = "Number of Availability Zones to use for the workload."
  type        = number
  default     = 2

  validation {
    condition     = var.availability_zone_count >= 2 && var.availability_zone_count <= 3
    error_message = "availability_zone_count must be between 2 and 3."
  }
}

variable "vpc_cidr" {
  description = "Primary IPv4 CIDR block for the VPC."
  type        = string
  default     = "10.20.0.0/16"

  validation {
    condition     = can(cidrnetmask(var.vpc_cidr))
    error_message = "vpc_cidr must be a valid IPv4 CIDR block."
  }
}

variable "deploy_application" {
  description = "Whether ECS services should run application tasks. Set true after the frontend/backend images have been pushed to ECR."
  type        = bool
  default     = false
}

variable "start_application_services" {
  description = "Whether frontend/backend ECS services should start during Terraform apply. Set false during an application release so migrations finish before new task revisions receive traffic."
  type        = bool
  default     = true
}

variable "frontend_image_tag" {
  description = "Immutable tag of the frontend image in the CloudStart ECR repository."
  type        = string
  default     = "v0.1.1"

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$", var.frontend_image_tag))
    error_message = "frontend_image_tag must be a valid ECR image tag."
  }
}

variable "backend_image_tag" {
  description = "Immutable tag of the backend image in the CloudStart ECR repository."
  type        = string
  default     = "v0.1.0"

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$", var.backend_image_tag))
    error_message = "backend_image_tag must be a valid ECR image tag."
  }
}

variable "frontend_container_name" {
  description = "ECS frontend container name."
  type        = string
  default     = "frontend"

  validation {
    condition     = can(regex("^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$", var.frontend_container_name))
    error_message = "frontend_container_name must be 1-63 characters and use letters, numbers, underscores, or hyphens."
  }
}

variable "backend_container_name" {
  description = "ECS backend container name."
  type        = string
  default     = "backend"

  validation {
    condition     = can(regex("^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$", var.backend_container_name))
    error_message = "backend_container_name must be 1-63 characters and use letters, numbers, underscores, or hyphens."
  }
}

variable "backend_container_port" {
  description = "TCP port exposed by the backend container."
  type        = number
  default     = 8000

  validation {
    condition     = var.backend_container_port >= 1 && var.backend_container_port <= 65535
    error_message = "backend_container_port must be between 1 and 65535."
  }
}

variable "frontend_health_check_path" {
  description = "ALB/ECS health check path for the frontend."
  type        = string
  default     = "/health"

  validation {
    condition     = startswith(var.frontend_health_check_path, "/")
    error_message = "frontend_health_check_path must start with '/'."
  }
}

variable "backend_health_check_path" {
  description = "ALB/ECS health check path for the backend."
  type        = string
  default     = "/health"

  validation {
    condition     = startswith(var.backend_health_check_path, "/")
    error_message = "backend_health_check_path must start with '/'."
  }
}

variable "frontend_task_cpu" {
  description = "Fargate CPU units for frontend tasks."
  type        = number
  default     = 256

  validation {
    condition     = contains([256, 512, 1024, 2048, 4096], var.frontend_task_cpu)
    error_message = "frontend_task_cpu must be one of the supported Fargate values: 256, 512, 1024, 2048, 4096."
  }
}

variable "frontend_task_memory" {
  description = "Fargate memory in MiB for frontend tasks."
  type        = number
  default     = 512

  validation {
    condition     = var.frontend_task_memory >= 512 && var.frontend_task_memory <= 30720
    error_message = "frontend_task_memory must be between 512 and 30720 MiB and compatible with the selected CPU."
  }
}

variable "backend_task_cpu" {
  description = "Fargate CPU units for backend tasks."
  type        = number
  default     = 256

  validation {
    condition     = contains([256, 512, 1024, 2048, 4096], var.backend_task_cpu)
    error_message = "backend_task_cpu must be one of the supported Fargate values: 256, 512, 1024, 2048, 4096."
  }
}

variable "backend_task_memory" {
  description = "Fargate memory in MiB for backend tasks."
  type        = number
  default     = 512

  validation {
    condition     = var.backend_task_memory >= 512 && var.backend_task_memory <= 30720
    error_message = "backend_task_memory must be between 512 and 30720 MiB and compatible with the selected CPU."
  }
}

variable "frontend_desired_task_count" {
  description = "Initial desired number of frontend ECS tasks when deployment is enabled."
  type        = number
  default     = 2

  validation {
    condition     = var.frontend_desired_task_count >= 0 && var.frontend_desired_task_count <= 20
    error_message = "frontend_desired_task_count must be between 0 and 20."
  }
}

variable "frontend_min_task_count" {
  description = "Minimum number of frontend ECS tasks."
  type        = number
  default     = 2

  validation {
    condition     = var.frontend_min_task_count >= 0 && var.frontend_min_task_count <= 20
    error_message = "frontend_min_task_count must be between 0 and 20."
  }
}

variable "frontend_max_task_count" {
  description = "Maximum number of frontend ECS tasks."
  type        = number
  default     = 6

  validation {
    condition     = var.frontend_max_task_count >= 1 && var.frontend_max_task_count <= 50
    error_message = "frontend_max_task_count must be between 1 and 50."
  }
}

variable "backend_desired_task_count" {
  description = "Initial desired number of backend ECS tasks when deployment is enabled."
  type        = number
  default     = 2

  validation {
    condition     = var.backend_desired_task_count >= 0 && var.backend_desired_task_count <= 20
    error_message = "backend_desired_task_count must be between 0 and 20."
  }
}

variable "backend_min_task_count" {
  description = "Minimum number of backend ECS tasks."
  type        = number
  default     = 2

  validation {
    condition     = var.backend_min_task_count >= 0 && var.backend_min_task_count <= 20
    error_message = "backend_min_task_count must be between 0 and 20."
  }
}

variable "backend_max_task_count" {
  description = "Maximum number of backend ECS tasks."
  type        = number
  default     = 6

  validation {
    condition     = var.backend_max_task_count >= 1 && var.backend_max_task_count <= 50
    error_message = "backend_max_task_count must be between 1 and 50."
  }
}

variable "frontend_cpu_target_utilization" {
  description = "Target CPU utilization for frontend service scaling."
  type        = number
  default     = 60

  validation {
    condition     = var.frontend_cpu_target_utilization >= 20 && var.frontend_cpu_target_utilization <= 90
    error_message = "frontend_cpu_target_utilization must be between 20 and 90."
  }
}

variable "frontend_memory_target_utilization" {
  description = "Target memory utilization for frontend service scaling."
  type        = number
  default     = 70

  validation {
    condition     = var.frontend_memory_target_utilization >= 20 && var.frontend_memory_target_utilization <= 90
    error_message = "frontend_memory_target_utilization must be between 20 and 90."
  }
}

variable "backend_cpu_target_utilization" {
  description = "Target CPU utilization for backend service scaling."
  type        = number
  default     = 60

  validation {
    condition     = var.backend_cpu_target_utilization >= 20 && var.backend_cpu_target_utilization <= 90
    error_message = "backend_cpu_target_utilization must be between 20 and 90."
  }
}

variable "backend_memory_target_utilization" {
  description = "Target memory utilization for backend service scaling."
  type        = number
  default     = 70

  validation {
    condition     = var.backend_memory_target_utilization >= 20 && var.backend_memory_target_utilization <= 90
    error_message = "backend_memory_target_utilization must be between 20 and 90."
  }
}

variable "db_name" {
  description = "Initial RDS database name."
  type        = string
  default     = "cloudstart"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,62}$", var.db_name))
    error_message = "db_name must start with a lowercase letter and contain only lowercase letters, numbers, or underscores."
  }
}

variable "db_username" {
  description = "RDS master username. Used only by the one-off database role bootstrap task; its password is managed by RDS/Secrets Manager."
  type        = string
  default     = "cloudstart_admin"

  validation {
    condition     = can(regex("^[a-zA-Z][a-zA-Z0-9_]{0,15}$", var.db_username))
    error_message = "db_username must be 1-16 characters, start with a letter, and contain only letters, numbers, or underscores."
  }
}

variable "db_runtime_username" {
  description = "PostgreSQL login used by the normal backend service. It receives DML privileges only."
  type        = string
  default     = "cloudstart_runtime"

  validation {
    condition     = can(regex("^[A-Za-z_][A-Za-z0-9_]{0,62}$", var.db_runtime_username))
    error_message = "db_runtime_username must be a valid PostgreSQL role identifier."
  }
}

variable "db_migrator_username" {
  description = "PostgreSQL login used only by the one-off Alembic migration task."
  type        = string
  default     = "cloudstart_migrator"

  validation {
    condition = (
      can(regex("^[A-Za-z_][A-Za-z0-9_]{0,62}$", var.db_migrator_username)) &&
      var.db_migrator_username != var.db_runtime_username &&
      var.db_migrator_username != var.db_username
    )
    error_message = "db_migrator_username must be a valid PostgreSQL role identifier, distinct from the runtime and RDS master usernames."
  }
}

variable "db_runtime_secret_arn" {
  description = "ARN of an externally provisioned Secrets Manager JSON secret with a password field for db_runtime_username. The password value must never enter Terraform."
  type        = string
  default     = ""

  validation {
    condition = (
      var.db_runtime_secret_arn == "" ||
      can(regex(
        "^arn:[^:]+:secretsmanager:${var.aws_region}:[0-9]{12}:secret:.+$",
        var.db_runtime_secret_arn,
      ))
    )
    error_message = "db_runtime_secret_arn must be empty or a Secrets Manager secret ARN in aws_region."
  }
}

variable "db_migrator_secret_arn" {
  description = "ARN of an externally provisioned Secrets Manager JSON secret with a password field for db_migrator_username. The password value must never enter Terraform."
  type        = string
  default     = ""

  validation {
    condition = (
      var.db_migrator_secret_arn == "" ||
      can(regex(
        "^arn:[^:]+:secretsmanager:${var.aws_region}:[0-9]{12}:secret:.+$",
        var.db_migrator_secret_arn,
      ))
    )
    error_message = "db_migrator_secret_arn must be empty or a Secrets Manager secret ARN in aws_region."
  }
}

variable "db_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.micro"

  validation {
    condition     = can(regex("^db\\.[a-z0-9.-]+$", var.db_instance_class))
    error_message = "db_instance_class must be a valid-looking RDS instance class such as db.t4g.micro."
  }
}

variable "db_engine_version" {
  description = "Major PostgreSQL version."
  type        = string
  default     = "16"

  validation {
    condition     = can(regex("^\\d{2}$", var.db_engine_version))
    error_message = "db_engine_version must be a two-digit PostgreSQL major version such as 16."
  }
}

variable "db_allocated_storage" {
  description = "Initial RDS storage in GiB."
  type        = number
  default     = 20

  validation {
    condition     = var.db_allocated_storage >= 20 && var.db_allocated_storage <= 16384
    error_message = "db_allocated_storage must be between 20 and 16384 GiB."
  }
}

variable "db_max_allocated_storage" {
  description = "Maximum RDS storage autoscaling cap in GiB."
  type        = number
  default     = 100

  validation {
    condition     = var.db_max_allocated_storage >= 20 && var.db_max_allocated_storage <= 16384
    error_message = "db_max_allocated_storage must be between 20 and 16384 GiB."
  }
}

variable "db_backup_retention_period" {
  description = "Number of days to retain automated RDS backups."
  type        = number
  default     = 1

  validation {
    condition     = var.db_backup_retention_period >= 1 && var.db_backup_retention_period <= 35
    error_message = "db_backup_retention_period must be between 1 and 35 days."
  }
}


variable "owner" {
  description = "Owner tag value."
  type        = string
  default     = "cloudstart"

  validation {
    condition     = length(trimspace(var.owner)) >= 2 && length(trimspace(var.owner)) <= 64
    error_message = "owner must contain between 2 and 64 non-space characters."
  }
}

variable "cost_center" {
  description = "Cost center tag value."
  type        = string
  default     = "cloudstart-mvp"

  validation {
    condition     = length(trimspace(var.cost_center)) >= 2 && length(trimspace(var.cost_center)) <= 64
    error_message = "cost_center must contain between 2 and 64 non-space characters."
  }
}

variable "repository_name" {
  description = "Repository name used for tagging."
  type        = string
  default     = "NOVA"

  validation {
    condition     = length(trimspace(var.repository_name)) >= 2 && length(trimspace(var.repository_name)) <= 100
    error_message = "repository_name must contain between 2 and 100 non-space characters."
  }
}

variable "alb_deletion_protection" {
  description = "Enable ALB deletion protection. Recommended for production."
  type        = bool
  default     = false
}

variable "rds_deletion_protection" {
  description = "Enable RDS deletion protection. Recommended for production."
  type        = bool
  default     = false
}

variable "acm_certificate_arn" {
  description = "Optional ARN of an already-issued ACM certificate in aws_region. When set, the ALB enables HTTPS and redirects HTTP to HTTPS."
  type        = string
  default     = ""

  validation {
    condition = (
      var.acm_certificate_arn == "" ||
      can(regex(
        "^arn:[^:]+:acm:${var.aws_region}:[0-9]{12}:certificate/[0-9a-fA-F-]{36}$",
        var.acm_certificate_arn,
      ))
    )
    error_message = "acm_certificate_arn must be empty or an ACM certificate ARN in aws_region."
  }
}

variable "alb_domain_name" {
  description = "DNS hostname covered by acm_certificate_arn. Required when HTTPS is enabled; DNS must be pointed to the ALB outside this stack."
  type        = string
  default     = ""

  validation {
    condition = (
      (var.acm_certificate_arn == "" && var.alb_domain_name == "") ||
      (
        var.acm_certificate_arn != "" &&
        can(regex("^[A-Za-z0-9.-]+\\.[A-Za-z]{2,}$", var.alb_domain_name))
      )
    )
    error_message = "Set both acm_certificate_arn and a valid alb_domain_name to enable HTTPS, or leave both empty."
  }
}


variable "monitoring_desired_count" {
  description = "Number of ECS monitoring tasks. The stack contains a stateful Zabbix server, so the MVP keeps one task by default."
  type        = number
  default     = 1

  validation {
    condition     = var.monitoring_desired_count == 1
    error_message = "monitoring_desired_count must be 1 in the current MVP because the Zabbix server is stateful and runs inside the monitoring task."
  }
}

variable "monitoring_task_cpu" {
  description = "Fargate CPU units for the combined Zabbix/Grafana monitoring task."
  type        = number
  default     = 1024

  validation {
    condition     = var.monitoring_task_cpu == 1024
    error_message = "Monitoring containers currently require 1024 CPU units (1 vCPU) in the MVP."
  }
}

variable "monitoring_task_memory" {
  description = "Fargate memory in MiB for Zabbix, Grafana, and the bootstrap container."
  type        = number
  default     = 4096

  validation {
    condition     = var.monitoring_task_memory >= 4096 && var.monitoring_task_memory <= 8192 && var.monitoring_task_memory % 1024 == 0
    error_message = "monitoring_task_memory must be 4096, 5120, 6144, 7168 or 8192 MiB with the bootstrap sidecar."
  }
}

variable "zabbix_server_image" {
  description = "Zabbix server PostgreSQL container image."
  type        = string
  default     = "zabbix/zabbix-server-pgsql:alpine-7.4.15"
}

variable "zabbix_web_image" {
  description = "Zabbix web interface PostgreSQL/Nginx container image."
  type        = string
  default     = "zabbix/zabbix-web-nginx-pgsql:alpine-7.4.15"
}

variable "grafana_image" {
  description = "Grafana OSS container image."
  type        = string
  default     = "grafana/grafana:13.2.3"
}

variable "grafana_zabbix_plugin" {
  description = "Grafana Zabbix plugin package and pinned plugin version."
  type        = string
  default     = "alexanderzobnin-zabbix-app@6.8.0"
}

variable "grafana_container_port" {
  description = "Grafana HTTP port inside the ECS monitoring task."
  type        = number
  default     = 3000

  validation {
    condition     = var.grafana_container_port >= 1 && var.grafana_container_port <= 65535
    error_message = "grafana_container_port must be between 1 and 65535."
  }
}

variable "grafana_admin_password" {
  description = "Initial Grafana administrator password. Required for monitoring deployment and stored in AWS Secrets Manager."
  type        = string
  sensitive   = true
  default     = null

  validation {
    condition     = var.grafana_admin_password == null || length(var.grafana_admin_password) >= 12
    error_message = "grafana_admin_password must contain at least 12 characters when provided."
  }
}

variable "monitoring_timezone" {
  description = "PHP timezone used by the Zabbix web interface."
  type        = string
  default     = "America/Sao_Paulo"
}

variable "monitoring_db_name" {
  description = "PostgreSQL database name used by Zabbix."
  type        = string
  default     = "zabbix"
}

variable "monitoring_db_username" {
  description = "PostgreSQL username used by Zabbix."
  type        = string
  default     = "zabbix"
}

variable "monitoring_db_engine_version" {
  description = "Major PostgreSQL version for the Zabbix database."
  type        = string
  default     = "16"

  validation {
    condition     = can(regex("^\\d{2}$", var.monitoring_db_engine_version))
    error_message = "monitoring_db_engine_version must be a two-digit PostgreSQL major version such as 16."
  }
}

variable "monitoring_db_instance_class" {
  description = "RDS instance class for the Zabbix database."
  type        = string
  default     = "db.t4g.micro"

  validation {
    condition     = can(regex("^db\\.[a-z0-9.-]+$", var.monitoring_db_instance_class))
    error_message = "monitoring_db_instance_class must be a valid-looking RDS instance class."
  }
}

variable "monitoring_db_allocated_storage" {
  description = "Initial monitoring RDS storage in GiB."
  type        = number
  default     = 20

  validation {
    condition     = var.monitoring_db_allocated_storage >= 20 && var.monitoring_db_allocated_storage <= 16384
    error_message = "monitoring_db_allocated_storage must be between 20 and 16384 GiB."
  }
}

variable "monitoring_db_max_allocated_storage" {
  description = "Maximum monitoring RDS storage autoscaling cap in GiB."
  type        = number
  default     = 100

  validation {
    condition     = var.monitoring_db_max_allocated_storage >= 20 && var.monitoring_db_max_allocated_storage <= 16384
    error_message = "monitoring_db_max_allocated_storage must be between 20 and 16384 GiB."
  }
}

variable "monitoring_db_backup_retention_period" {
  description = "Number of days to retain automated backups for the monitoring database."
  type        = number
  default     = 1

  validation {
    condition     = var.monitoring_db_backup_retention_period >= 1 && var.monitoring_db_backup_retention_period <= 35
    error_message = "monitoring_db_backup_retention_period must be between 1 and 35 days."
  }
}


variable "backend_auth_secret_arn" {
  description = "Optional ARN of a Secrets Manager JSON secret containing backend JWT and OAuth settings. Required when deploy_application is true."
  type        = string
  default     = ""

  validation {
    condition = (
      var.backend_auth_secret_arn == "" ||
      can(regex(
        "^arn:[^:]+:secretsmanager:[^:]+:[0-9]{12}:secret:.+$",
        var.backend_auth_secret_arn,
      ))
    )
    error_message = "backend_auth_secret_arn must be empty or a valid Secrets Manager secret ARN."
  }
}


variable "enable_nat_gateways" {
  description = "Whether per-AZ NAT Gateways and their public IPv4 allocations should exist. Disable only while application services are not being started."
  type        = bool
  default     = true

  validation {
    condition     = var.enable_nat_gateways || !var.start_application_services
    error_message = "NAT Gateways cannot be disabled while start_application_services is true."
  }
}

variable "enable_public_alb" {
  description = "Whether the public Application Load Balancer, listeners, and target groups should exist. Disable only while application services are not being started."
  type        = bool
  default     = true

  validation {
    condition     = var.enable_public_alb || !var.start_application_services
    error_message = "The public ALB cannot be disabled while start_application_services is true."
  }
}

variable "db_multi_az" {
  description = "Opt-in Multi-AZ for the future isolated non-development application database. Development remains single-AZ."
  type        = bool
  default     = true
}

variable "monitoring_db_multi_az" {
  description = "Opt-in Multi-AZ for the future isolated non-development monitoring database. Development remains single-AZ."
  type        = bool
  default     = true
}

variable "monitoring_alarm_sns_topic_arn" {
  description = "Optional existing authorized SNS topic for monitoring incident notifications. Empty disables notification delivery, not alarm evaluation."
  type        = string
  default     = ""

  validation {
    condition     = var.monitoring_alarm_sns_topic_arn == "" || can(regex("^arn:aws:sns:${var.aws_region}:[0-9]{12}:[A-Za-z0-9_-]+$", var.monitoring_alarm_sns_topic_arn))
    error_message = "Use an existing SNS topic ARN in the selected region."
  }
}

variable "finops_enable_budget" {
  description = "Opt in to separately reviewed AWS Budgets configuration."
  type        = bool
  default     = false
}

variable "finops_monthly_budget_usd" {
  description = "Explicitly approved monthly USD alert threshold, not a spending cap."
  type        = number
  default     = 0
}

variable "finops_budget_scope" {
  description = "account-total for standalone/member billing scope, linked-account only after management-account filter compatibility review."
  type        = string
  default     = ""
}

variable "finops_budget_sns_topic_arn" {
  description = "Existing same-account SNS topic with separately approved Budgets publish policy and confirmed subscription."
  type        = string
  default     = ""
}

variable "finops_calculator_estimate_id" {
  description = "Optional existing AWS Pricing Calculator workload estimate UUID. The ECS collector only reads it."
  type        = string
  default     = ""

  validation {
    condition     = var.finops_calculator_estimate_id == "" || can(regex("^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$", var.finops_calculator_estimate_id))
    error_message = "finops_calculator_estimate_id must be empty or an existing lowercase UUID."
  }
}

variable "finops_cost_anomaly_monitor_arn" {
  description = "Optional existing AWS Cost Anomaly Detection monitor ARN. The ECS collector only reads anomalies; it never creates monitors."
  type        = string
  default     = ""

  validation {
    condition     = var.finops_cost_anomaly_monitor_arn == "" || can(regex("^arn:aws:ce::[0-9]{12}:anomalymonitor/.+$", var.finops_cost_anomaly_monitor_arn))
    error_message = "finops_cost_anomaly_monitor_arn must be empty or an existing Cost Anomaly Detection monitor ARN."
  }
}

variable "finops_collection_interval_seconds" {
  description = "FinOps ECS operational sampling interval. Billing refresh remains hourly."
  type        = number
  default     = 900

  validation {
    condition     = var.finops_collection_interval_seconds >= 300 && var.finops_collection_interval_seconds <= 3600 && floor(var.finops_collection_interval_seconds) == var.finops_collection_interval_seconds
    error_message = "FinOps collection interval must be a whole number between 300 and 3600 seconds."
  }
}

variable "monitoring_readonly_candidate" {
  description = "Opt in only in an isolated sandbox after reviewing wrapper image digests and Fargate mount compatibility. Existing monitoring stays unchanged by default."
  type        = bool
  default     = false
}

variable "monitoring_protected_account_id" {
  description = "Explicit protected operational account ID; must differ from the selected sandbox account when testing read-only monitoring."
  type        = string
  default     = ""
}

variable "frontend_image_digest" {
  description = "Optional reviewed immutable frontend image digest; overrides the legacy image tag."
  type        = string
  default     = ""

  validation {
    condition     = var.frontend_image_digest == "" || can(regex("^sha256:[0-9a-f]{64}$", var.frontend_image_digest))
    error_message = "Use an exact sha256 image digest."
  }
}

variable "backend_image_digest" {
  description = "Optional reviewed immutable backend image digest for API, bootstrap and migration tasks."
  type        = string
  default     = ""

  validation {
    condition     = var.backend_image_digest == "" || can(regex("^sha256:[0-9a-f]{64}$", var.backend_image_digest))
    error_message = "Use an exact sha256 image digest."
  }
}

variable "monitoring_readonly_repositories" {
  description = "Opt in to protected immutable repositories in a distinct sandbox; prepare before publishing wrapper images."
  type        = bool
  default     = false
}

variable "observability_cost_approved" {
  description = "Explicit operator approval for optional telemetry costs; not a spending cap."
  type        = bool
  default     = false
}

variable "observability_alb_logs" {
  description = "Enable traditional ALB access log delivery to dedicated SSE-S3 bucket."
  type        = bool
  default     = false
}

variable "observability_vpc_flow_logs" {
  description = "Enable VPC ALL flow logs to KMS-encrypted CloudWatch Logs."
  type        = bool
  default     = false
}

variable "observability_rds_logs" {
  description = "Enable PostgreSQL/upgrade log exports and basic RDS capacity alarms."
  type        = bool
  default     = false
}

variable "observability_alb_retention_days" {
  description = "Retention of ALB log objects and noncurrent versions."
  type        = number
  default     = 30
  validation {
    condition     = var.observability_alb_retention_days >= 30 && var.observability_alb_retention_days <= 365 && floor(var.observability_alb_retention_days) == var.observability_alb_retention_days
    error_message = "Choose 30 to 365 whole days."
  }
}

variable "observability_cloudwatch_retention_days" {
  description = "Retention for opt-in encrypted CloudWatch log groups; minimum one year for security policy compliance."
  type        = number
  default     = 365
  validation {
    condition     = contains([365, 400, 545, 731], var.observability_cloudwatch_retention_days)
    error_message = "Choose a supported retention period of at least 365 days."
  }
}

variable "observability_rds_connection_threshold" {
  description = "Initial connection count alarm threshold, calibrate against actual database limits."
  type        = number
  default     = 80
  validation {
    condition     = var.observability_rds_connection_threshold >= 1 && var.observability_rds_connection_threshold <= 10000 && floor(var.observability_rds_connection_threshold) == var.observability_rds_connection_threshold
    error_message = "Choose a positive whole connection threshold."
  }
}

variable "enable_managed_notification_topics" {
  description = "Prepare separate encrypted SNS topics without subscribers or implicit wiring."
  type        = bool
  default     = false
}

variable "enable_jwt_secondary_verification" {
  description = "Inject secondary verification-only key and absolute Unix deadline from existing backend secret. Prepare both fields and deploy compatible code first."
  type        = bool
  default     = false

  validation {
    condition     = !var.enable_jwt_secondary_verification || var.backend_auth_secret_arn != ""
    error_message = "JWT rollover requires the existing backend authentication secret."
  }
}

variable "grafana_independent_storage_initialization" {
  description = "Initialize independently generated storage credentials on a fresh isolated sandbox only. Existing storage keys must never be silently changed."
  type        = bool
  default     = false
}

variable "grafana_initial_database_password" {
  description = "Independent initial Grafana database password; supply through a private file only."
  type        = string
  sensitive   = true
  default     = null
}

variable "grafana_initial_encryption_key" {
  description = "Independent initial Grafana encryption key; supply through a private file only."
  type        = string
  sensitive   = true
  default     = null
}

variable "zabbix_initial_api_password" {
  description = "Independent Zabbix Admin API password used by fresh, legacy-migration and steady monitoring modes; supply through a private input file."
  type        = string
  sensitive   = true
  default     = null
}

variable "zabbix_api_password_mode" {
  description = "Explicit monitoring credential lifecycle: fresh for a distinct empty sandbox, legacy for one approved current-to-new password migration, steady after legacy removal; disabled blocks monitoring task deployment."
  type        = string
  default     = "disabled"

  validation {
    condition     = contains(["disabled", "fresh", "legacy", "steady"], var.zabbix_api_password_mode)
    error_message = "Choose disabled, fresh, legacy or steady Zabbix credential mode."
  }
}

variable "zabbix_legacy_api_password" {
  description = "Existing Zabbix Admin API password used only for the one-time legacy migration mode; remove after the new credential has been verified."
  type        = string
  sensitive   = true
  default     = null
}

variable "zabbix_legacy_rotation_approved" {
  description = "Explicit operator approval for the one-time current Admin password to independent password migration in the existing development environment."
  type        = bool
  default     = false
}

variable "backend_verify_rds_tls" {
  description = "Opt in to PostgreSQL verify-full for backend, migration and database bootstrap with an independently reviewed regional CA and compatible image digest."
  type        = bool
  default     = false

  validation {
    condition = !var.backend_verify_rds_tls || (
      var.environment == "dev" &&
      var.aws_region == "us-east-1" &&
      var.backend_image_digest != "" &&
      length(var.rds_ca_bundle_pem) > 0 &&
      length(var.rds_ca_bundle_pem) <= 16384 &&
      can(regex("^[0-9a-f]{64}$", var.rds_ca_bundle_sha256)) &&
      sha256(var.rds_ca_bundle_pem) == var.rds_ca_bundle_sha256
    )
    error_message = "Verified RDS TLS requires a reviewed image digest and exact regional CA bundle hash."
  }
}

variable "rds_ca_bundle_pem" {
  description = "Reviewed public regional RDS CA certificate bundle (not a private key)."
  type        = string
  default     = ""
}

variable "rds_ca_bundle_sha256" {
  description = "Independently reviewed SHA-256 of the regional RDS CA bundle bytes."
  type        = string
  default     = ""
}

variable "monitoring_db_init_verify_rds_tls" {
  description = "Sandbox-only candidate: authenticate the RDS hostname and regional CA in the Grafana PostgreSQL one-shot initializer."
  type        = bool
  default     = false
}

variable "monitoring_clients_verify_rds_tls" {
  description = "Sandbox candidate for Grafana and both Zabbix database clients with a read-only reviewed CA volume."
  type        = bool
  default     = false
}
