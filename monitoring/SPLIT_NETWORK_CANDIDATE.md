# Split monitoring network foundation

This sandbox-only opt-in stage adds a private Cloud Map namespace/registries and five component-specific security groups. The separate split-task candidate declares four Fargate task-definition families. A separate service-registration candidate may attach ECS services to these registries with `desired_count=0`; it creates no running tasks or Cloud Map instances. The network foundation itself creates no ECS services or ALB listener/target-group attachments. The existing combined monitoring task and database rules remain untouched.

Enable `monitoring_private_discovery_candidate` and `monitoring_split_network_candidate` only in a distinct reviewed dev account. The namespace and registry resources can incur Route 53 / Cloud Map charges. Existing deployment OIDC roles may not authorize these resources; review a separate scoped plan and permissions before applying.

## Peer paths

| Source security group | Target security group | TCP | Purpose |
|---|---|---:|---|
| collector | grafana | 8443 | Grafana API through Nginx mTLS proxy |
| collector | zabbix-web | 8443 | Zabbix Web API with client certificate |
| grafana | zabbix-web | 8443 | Grafana Zabbix datasource with its own client certificate |
| collector | zabbix-server | 10051 | Zabbix trapper sender with client certificate |
| zabbix-web | zabbix-server | 10051 | Zabbix frontend-to-server TLS with client certificate |
| zabbix-server | zabbix-web | 8080 | HTTP health probe only |
| zabbix-server | grafana | `grafana_container_port` (default 3000) | HTTP health probe only |

The two HTTP health-probe routes are restricted to the Zabbix Server security group. They are not opened to the Collector or the public ALB. The public ALB security group, when `enable_public_alb` is true, is allowed to reach only Grafana's configured HTTP port; this candidate does not attach an ALB target group or change public listeners. The Grafana mTLS proxy listener on 8443 is private and is not exposed by the ALB rule.

## Database and egress

| Source security groups | Target | TCP |
|---|---|---:|
| grafana, zabbix-web, zabbix-server, db-init | monitoring RDS | 5432 |
| all split component tasks | HTTPS egress | 443 |

The Collector cannot reach the database directly. HTTPS egress supports image pulls, logs, Secrets Manager and required AWS APIs; it is not destination-restricted. Task definitions use separate execution/task roles and per-component secret assignments, but those identities and secret values are separate candidate gates.

## Remaining gates

The component security groups are consumed only by the zero-task service-registration candidate when its separate flag is enabled. They do not start workloads. Task placement and service scale-up remain separately reviewed. The Checkov CKV2_AWS_5 exception is limited to this preparation phase and must be removed when attachment is implemented. Before activating services, validate certificate chains and hostnames, positive/negative mTLS handshakes, security-group reachability, Cloud Map registration health, DB access boundaries, and a one-writer cutover/rollback plan.

A DNS registry entry is not proof of endpoint availability or identity. Review deletion of candidate resources only after stopping their consumers. Do not use this stage as evidence that split ECS is operational.
