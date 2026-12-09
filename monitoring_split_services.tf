# Registers the split ECS service objects with zero desired tasks only.
# No ALB target group/listener attachment and no workload launch are part of this stage.
variable "monitoring_split_service_registration_candidate" {
  description = "Register split ECS services at desired_count zero and bind private Cloud Map registries; never starts tasks."
  type        = bool
  default     = false

  validation {
    condition = !var.monitoring_split_service_registration_candidate || (
      var.monitoring_split_task_definitions_candidate &&
      var.monitoring_split_identity_candidate &&
      var.monitoring_split_network_candidate &&
      var.monitoring_private_discovery_candidate
    )
    error_message = "Service registration requires split task definitions, split identities, private security groups and private Cloud Map discovery."
  }
}

locals {
  monitoring_split_service_names = toset(["zabbix-server", "zabbix-web", "grafana", "collector"])
}

resource "aws_ecs_service" "monitoring_split" {
  for_each = var.monitoring_split_service_registration_candidate ? local.monitoring_split_service_names : toset([])

  name                = "${local.name}-monitoring-split-${each.key}"
  cluster             = aws_ecs_cluster.this.id
  task_definition     = aws_ecs_task_definition.monitoring_split[each.key].arn
  desired_count       = 0
  launch_type         = "FARGATE"
  scheduling_strategy = "REPLICA"

  # This phase registers metadata and Cloud Map only. Do not attach a target
  # group or change the legacy Grafana listener while all split services are empty.
  availability_zone_rebalancing      = "DISABLED"
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  enable_execute_command             = false
  enable_ecs_managed_tags            = true
  propagate_tags                     = "SERVICE"

  network_configuration {
    subnets          = [for subnet in aws_subnet.private_app : subnet.id]
    security_groups  = [aws_security_group.monitoring_split[each.key].id]
    assign_public_ip = false
  }

  service_registries {
    registry_arn = aws_service_discovery_service.monitoring_split[each.key].arn
  }

  lifecycle {
    precondition {
      condition = (
        var.monitoring_split_task_definitions_candidate &&
        var.monitoring_split_identity_candidate &&
        var.monitoring_split_network_candidate &&
        var.monitoring_private_discovery_candidate &&
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id
      )
      error_message = "Split ECS service registration requires the separately gated dev task definitions, identities, private network and discovery namespace."
    }
  }

  depends_on = [
    aws_ecs_task_definition.monitoring_split,
    aws_iam_role_policy.monitoring_split_execution,
    aws_iam_role_policy.monitoring_split_collector,
    aws_iam_role_policy.monitoring_split_grafana,
    aws_service_discovery_service.monitoring_split
  ]

  tags = merge(local.global_tags, {
    Name      = "${local.name}-monitoring-split-${each.key}"
    Component = "monitoring-split-${each.key}"
  })
}

output "monitoring_split_service_ids" {
  description = "Split ECS service identifiers registered with desired_count zero; no tasks are launched."
  value       = { for name, service in aws_ecs_service.monitoring_split : name => service.id }
}
