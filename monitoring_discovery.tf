# Private discovery foundation only; no service instances or ECS changes.
variable "monitoring_private_discovery_candidate" {
  description = "Create an empty monitoring Cloud Map namespace in a distinct dev sandbox for reviewed discovery testing."
  type        = bool
  default     = false
}

resource "aws_service_discovery_private_dns_namespace" "monitoring" {
  count = var.monitoring_private_discovery_candidate ? 1 : 0

  name        = "monitoring.${local.name}.internal"
  description = "Private DNS foundation for future isolated monitoring services"
  vpc         = aws_vpc.this.id

  lifecycle {
    precondition {
      condition = (
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id
      )
      error_message = "Private monitoring discovery requires an explicitly distinct dev sandbox."
    }
  }

  tags = merge(local.global_tags, {
    Component = "monitoring"
  })
}

output "monitoring_private_discovery_namespace_id" {
  description = "Optional empty private Cloud Map namespace; no ECS registrations yet."
  value       = try(aws_service_discovery_private_dns_namespace.monitoring[0].id, null)
}

output "monitoring_private_discovery_candidate_endpoints" {
  description = "Reserved future endpoint names only; not resolvable until reviewed ECS service registration."
  value = var.monitoring_private_discovery_candidate ? {
    for component in ["grafana", "zabbix-web", "zabbix-server", "collector"] :
    component => "${component}.${aws_service_discovery_private_dns_namespace.monitoring[0].name}"
  } : {}
}
