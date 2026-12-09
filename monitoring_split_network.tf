# Network and registry foundation for split monitoring. This intentionally
# creates no ECS services or task registrations, even when enabled.
variable "monitoring_split_network_candidate" {
  description = "Prepare private monitoring registries and security groups in a distinct dev sandbox; no tasks are started."
  type        = bool
  default     = false
}

locals {
  monitoring_split_components = toset(["grafana", "zabbix-web", "zabbix-server", "collector", "db-init"])
  monitoring_split_registries = toset(["grafana", "zabbix-web", "zabbix-server", "collector"])
  monitoring_split_db_clients = toset(["grafana", "zabbix-web", "zabbix-server", "db-init"])

  # API traffic between tasks uses mTLS on 8443/10051. The only plaintext
  # health probes are Zabbix Server -> Web:8080 and Server -> Grafana:3000,
  # both restricted to the Zabbix Server security group.
  monitoring_split_edges = {
    collector_grafana     = { source = "collector", target = "grafana", port = 8443 }
    collector_web         = { source = "collector", target = "zabbix-web", port = 8443 }
    grafana_web           = { source = "grafana", target = "zabbix-web", port = 8443 }
    collector_server      = { source = "collector", target = "zabbix-server", port = 10051 }
    web_server            = { source = "zabbix-web", target = "zabbix-server", port = 10051 }
    server_web_health     = { source = "zabbix-server", target = "zabbix-web", port = 8080 }
    server_grafana_health = { source = "zabbix-server", target = "grafana", port = 3000 }
  }
}

resource "aws_service_discovery_service" "monitoring_split" {
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_registries : toset([])

  name = each.key

  dns_config {
    namespace_id   = try(aws_service_discovery_private_dns_namespace.monitoring[0].id, "")
    routing_policy = "MULTIVALUE"

    dns_records {
      ttl  = 10
      type = "A"
    }
  }

  health_check_custom_config {
    failure_threshold = 1
  }

  lifecycle {
    precondition {
      condition     = var.monitoring_private_discovery_candidate
      error_message = "Split registries require the private monitoring namespace candidate."
    }
  }

  tags = merge(local.global_tags, {
    Component = "monitoring-${each.key}"
  })
}

resource "aws_security_group" "monitoring_split" {
  #checkov:skip=CKV2_AWS_5:Sandbox-only network preparation; intentionally unattached until independently reviewed ECS task registration.
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_components : toset([])

  name        = "${local.name}-mon-${each.key}-sg"
  description = "Private split monitoring ${each.key} task security group"
  vpc_id      = aws_vpc.this.id

  lifecycle {
    precondition {
      condition = (
        var.monitoring_private_discovery_candidate &&
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id
      )
      error_message = "Split monitoring network requires an explicitly distinct dev sandbox."
    }
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-mon-${each.key}-sg"
    Component = "monitoring-${each.key}"
  })
}

resource "aws_vpc_security_group_ingress_rule" "monitoring_split_peer" {
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_edges : {}

  security_group_id            = aws_security_group.monitoring_split[each.value.target].id
  referenced_security_group_id = aws_security_group.monitoring_split[each.value.source].id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
  description                  = "Private monitoring ${each.value.source} to ${each.value.target}"
}

resource "aws_vpc_security_group_egress_rule" "monitoring_split_peer" {
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_edges : {}

  security_group_id            = aws_security_group.monitoring_split[each.value.source].id
  referenced_security_group_id = aws_security_group.monitoring_split[each.value.target].id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
  description                  = "Private monitoring ${each.value.source} to ${each.value.target}"
}

resource "aws_vpc_security_group_ingress_rule" "monitoring_db_from_split" {
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_db_clients : toset([])

  security_group_id            = aws_security_group.monitoring_db.id
  referenced_security_group_id = aws_security_group.monitoring_split[each.key].id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "Monitoring PostgreSQL from ${each.key}"
}

resource "aws_vpc_security_group_egress_rule" "monitoring_split_to_db" {
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_db_clients : toset([])

  security_group_id            = aws_security_group.monitoring_split[each.key].id
  referenced_security_group_id = aws_security_group.monitoring_db.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "Monitoring PostgreSQL from ${each.key}"
}

#trivy:ignore:AWS-0104
resource "aws_vpc_security_group_egress_rule" "monitoring_split_https" {
  for_each = var.monitoring_split_network_candidate ? local.monitoring_split_components : toset([])

  security_group_id = aws_security_group.monitoring_split[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "HTTPS for image pulls, logs, secrets and required AWS API access"
}

resource "aws_vpc_security_group_ingress_rule" "monitoring_split_grafana_from_alb" {
  count = var.monitoring_split_network_candidate && var.enable_public_alb ? 1 : 0

  security_group_id            = aws_security_group.monitoring_split["grafana"].id
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = var.grafana_container_port
  to_port                      = var.grafana_container_port
  ip_protocol                  = "tcp"
  description                  = "Public ALB to split Grafana HTTP listener; Collector uses private mTLS proxy port 8443"
}

output "monitoring_split_security_group_ids" {
  description = "Candidate network groups; not attached to running tasks."
  value       = { for name, sg in aws_security_group.monitoring_split : name => sg.id }
}

output "monitoring_split_registry_arns" {
  description = "Candidate private registries; no instances registered."
  value       = { for name, service in aws_service_discovery_service.monitoring_split : name => service.arn }
}
