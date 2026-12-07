# Monitoring separation: sender transport candidate

This change does not split ECS tasks or activate remote traffic. Existing loopback defaults are preserved. The collector can use a private DNS endpoint only when a CA, client certificate and key are supplied; it verifies the server hostname and requires TLS 1.2 or later. Existing trapper ACL mismatches fail closed; no existing item is rewritten automatically.

## Before enabling remote mode
- Provision private DNS and per-component security groups; allow TCP 10051 only from the collector security group. Verify forward/reverse resolution of the collector source name with the Zabbix trapper.
- Configure Zabbix server certificate/key/CA and certificate-only incoming connections on the relevant monitored hosts, restricting issuer and subject. Validate real mTLS interoperability with the exact Zabbix image.
- Mount certificates using a reviewed runtime mechanism; never commit private keys. Configure NOVA_ZABBIX_SENDER_HOST, NOVA_ZABBIX_TRAPPER_HOST, NOVA_ZABBIX_SENDER_CA, NOVA_ZABBIX_SENDER_CERT, NOVA_ZABBIX_SENDER_KEY.
- Replace loopback HTTP API URLs with private authenticated TLS endpoints; separate execution/task IAM roles and secrets.
- Quiesce the old writer, inventory and review managed item ACLs, update them explicitly, wait for Zabbix cache refresh, start one new writer, reconcile cursors and verify acknowledgements and metric freshness. Roll back by stopping the new writer first, restoring old ACLs and restarting the old task.
- Keep remote configuration disabled until sandbox tests prove negative certificate/hostname checks, no duplicate writes, network isolation and rollback.

No AWS changes are made by this commit. Unit tests use mocks and do not establish real Zabbix TLS compatibility.
