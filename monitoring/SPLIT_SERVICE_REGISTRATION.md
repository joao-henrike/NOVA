# NOVA split monitoring — zero-task service registration candidate

## Scope

`monitoring_split_services.tf` is a separate, opt-in stage after task definitions, identity metadata, private security groups and Cloud Map registries have been reviewed. Its flag `monitoring_split_service_registration_candidate` defaults to `false`.

When enabled, this stage registers four ECS Fargate service objects (Zabbix Server, Zabbix Web, Grafana and Collector) with **`desired_count = 0`**. It associates each service with its dedicated task definition, private subnet set, component security group and private Cloud Map A-record registry. With zero desired tasks, there are no task ENIs or service instances in Cloud Map.

The resource deliberately has no `load_balancer` block, no ALB target group and no listener rule. The existing combined monitoring service, current Grafana target group, listener rule and public traffic path remain unchanged. No Fargate task is launched by this stage.

## Required gates

- `monitoring_split_task_definitions_candidate=true`
- `monitoring_split_identity_candidate=true`
- `monitoring_split_network_candidate=true`
- `monitoring_private_discovery_candidate=true`
- `monitoring_split_service_registration_candidate=true`
- Distinct protected development account, `us-east-1`, private application subnets and reviewed per-component security groups.
- Seeded Secrets Manager payloads and valid certificate material are **not** created by this stage. Task execution will fail until the separate secret-seeding and live TLS acceptance work is completed.

## Next changes required before any workload or public cutover

1. Verify the registered service objects and Cloud Map configuration in a separate sandbox plan; confirm zero desired/running/pending tasks.
2. Seed and validate the 12 split secret payloads with the exact schemas in [SPLIT_TASK_DEFINITIONS.md](SPLIT_TASK_DEFINITIONS.md).
3. Perform real positive and negative mTLS handshakes using the exact image digests and hostnames. Do not infer handshake success from Terraform validation.
4. Launch the dedicated fresh DB initializer only after backup, database ownership and SQL audit review, using an explicitly authorized RunTask.
5. Add a separate reviewed service activation change for desired counts, Grafana target group attachment, listener routing, health checks and rollback order. Preserve the combined monitoring service until the split topology has passed all acceptance gates.
6. Obtain explicit authorization before any `terraform apply`, task launch, service scale-up, listener change, writer cutover or secret rotation.

This source change does not apply Terraform, seed secrets, create certificates, launch tasks, scale services, attach the ALB, or change the existing combined monitoring service.
