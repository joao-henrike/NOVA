# Monitoring separation: sender transport candidate

This change does not split ECS tasks or activate remote traffic. Existing loopback defaults are preserved. The collector can use a private DNS endpoint only when a CA, client certificate, key, issuer and subject are supplied; it verifies the server hostname and requires TLS 1.2 or later. In remote mode, newly created Zabbix hosts are configured for certificate-only incoming data (tls_accept=4) and pin the exact certificate issuer/subject. Existing hosts must already match all three values; the collector does not rewrite host TLS policy or item trapper ACLs automatically.

## Before enabling remote mode
- Provision private DNS and per-component security groups; allow TCP 10051 only from the collector security group. Verify forward/reverse resolution of the collector source name with the Zabbix trapper.
- Configure Zabbix server certificate/key/CA and certificate-only incoming connections on the relevant monitored hosts, restricting issuer and subject. Validate real mTLS interoperability with the exact Zabbix image.
- Mount certificates using a reviewed runtime mechanism; never commit private keys. Configure NOVA_ZABBIX_SENDER_HOST, NOVA_ZABBIX_TRAPPER_HOST, NOVA_ZABBIX_SENDER_CA, NOVA_ZABBIX_SENDER_CERT, NOVA_ZABBIX_SENDER_KEY, NOVA_ZABBIX_SENDER_ISSUER and NOVA_ZABBIX_SENDER_SUBJECT. For the official Zabbix 7.4 server image, the server task must use ZBX_TLSLISTEN=required, ZBX_TLSCAFILE, ZBX_TLSCERTFILE and ZBX_TLSKEYFILE with the matching CA and server identity.
- Replace loopback HTTP API URLs with private authenticated TLS endpoints; separate execution/task IAM roles and secrets.
- Quiesce the old writer, inventory and review managed item ACLs, update them explicitly, wait for Zabbix cache refresh, start one new writer, reconcile cursors and verify acknowledgements and metric freshness. Roll back by stopping the new writer first, restoring old ACLs and restarting the old task.
- Keep remote configuration disabled until sandbox tests prove negative certificate/hostname checks, no duplicate writes, network isolation and rollback.

No AWS changes are made by this commit. Unit tests use mocks and do not establish real Zabbix TLS compatibility.

## Zabbix host-side certificate policy

The Collector's remote sender mode now has a matching Zabbix API contract. A newly created managed host gets `tls_accept=4` (certificate only), plus the explicitly configured `tls_issuer` and `tls_subject` values for the Collector certificate. Existing hosts are read with these three fields and accepted only when they exactly match. A mismatch stops provisioning with a manual-review error; the code does not call `host.update`, alter `tls_connect`, rewrite a trapper item, or weaken a host to accommodate the new writer. This is intentionally a migration boundary because existing hosts may also carry agent/proxy interfaces and trust policy.

For the official Zabbix Server 7.4 image, server-side trapper TLS is configured with `ZBX_TLSLISTEN=required`, `ZBX_TLSCAFILE`, `ZBX_TLSCERTFILE` and `ZBX_TLSKEYFILE`. Do not enable remote sender mode until these values and the matching private secret mounts have been reviewed on the exact image digest. The issuer/subject strings must use the precise X.509 DN representation accepted by the deployed Zabbix version and must match the client certificate. Unit tests prove only configuration contracts; they do not prove a live TLS handshake.
