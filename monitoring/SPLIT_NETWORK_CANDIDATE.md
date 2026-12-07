# Split monitoring network foundation

This is a sandbox-only opt-in stage. It adds private Cloud Map service registries and five component-specific security groups. No ECS tasks, public listeners, or instances are created. The existing monitoring task and its database rules are untouched.

Enable `monitoring_private_discovery_candidate` and `monitoring_split_network_candidate` only in a distinct reviewed dev account. The namespace and registry resources can incur Route 53 / Cloud Map charges. Existing deployment OIDC roles may not authorize these resources; review a separate scoped plan and permissions before applying.

| Source | Target | TCP |
| --- | --- | --- |
| collector | Grafana, Zabbix Web | 8443 |
| Grafana | Zabbix Web | 8443 |
| collector, Zabbix Web | Zabbix Server | 10051 |
| Zabbix Server | Grafana, Zabbix Web | 8443 |
| Grafana, Zabbix Web, Zabbix Server, db-init | monitoring RDS | 5432 |
| all component tasks | HTTPS egress | 443 |

8443 is reserved for future TLS listeners, not the current HTTP ports. No public ingress or ALB cutover is included. Port 10051 is network-restricted; authentication requires separately verified Zabbix server configuration. HTTPS egress supports image pulls and AWS APIs; it is not destination-restricted. The collector cannot reach the database directly. The new groups intentionally remain unattached until tasks are reviewed; the Checkov CKV2_AWS_5 exception is limited to this preparation phase and must be removed when attachment is implemented.

Before activating tasks: provision per-task CA distribution, secure API listeners and trust, exact IAM and secrets, a one-writer cutover, private discovery and negative network tests, and a reversible ALB migration. A DNS registry entry is not proof of endpoint availability or identity. Review deletion of candidate resources only after stopping their consumers. Do not use this stage as evidence that split ECS is operational.
