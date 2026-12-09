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

## Grafana datasource mTLS candidate

The bootstrap can optionally provision the Grafana Zabbix datasource with TLS client authentication. Set `NOVA_GRAFANA_ZABBIX_TLS_MODE=mtls`, set `GRAFANA_ZABBIX_URL` to a private `https://*.internal:8443/api_jsonrpc.php` endpoint (or provide `ZABBIX_URL` as that endpoint), and provide absolute file paths through `NOVA_GRAFANA_ZABBIX_CA_FILE`, `NOVA_GRAFANA_ZABBIX_CLIENT_CERT_FILE` and `NOVA_GRAFANA_ZABBIX_CLIENT_KEY_FILE`. The client key must be a regular file with no group/world permissions; CA and client material must be valid PEM files. The bootstrap provisions `tlsAuth=true`, `tlsAuthWithCACert=true`, `tlsSkipVerify=false` and writes CA/certificate/key only to Grafana `secureJsonData`, not ordinary `jsonData`. When the mode is `disabled` (default), the existing local URL and datasource behavior are unchanged.

This is a client-side provisioning capability, not a completed server configuration. Zabbix Web must separately enable HTTPS and require/verify client certificates using its Nginx TLS configuration and a CA that trusts the Grafana client certificate. The stock official image exposes an HTTPS listener only when its server certificate, key and DH parameters are mounted; its default TLS include does not itself enforce client-certificate verification.  Do not set the mode to `mtls` until those server-side conditions are in place. The private keys are never committed; no certificate files or secret versions are created by this candidate.

## Zabbix Web server-side mTLS wrapper

The read-only wrapper candidate overrides only the upstream Nginx `server-ssl.conf` include. It preserves the official Zabbix 7.4 certificate/key/DH-parameter paths, TLS 1.2/1.3 versions, cipher suite and HSTS header, then adds `ssl_client_certificate /etc/ssl/nginx/client-ca.crt`, `ssl_verify_client on` and `ssl_verify_depth 2`. Thus a TLS listener enabled on port 8443 requires an authorized client certificate; the stock HTTP listener on port 8080 is unchanged and must remain private.

The wrapper image declares `/etc/ssl/nginx` as a volume. The image-publisher's temporary Docker context includes only the Dockerfile and this reviewed non-secret Nginx include; it does not copy `.deploy`, certificates or keys. The future ECS task must mount `ssl.crt`, `ssl.key`, `dhparam.pem` and `client-ca.crt` into that path with the correct ownership and private-key permissions. No certificate files, secret versions or task mounts are created by this candidate. The existing wrapper publication flow still requires explicit image/repository review and sandbox approval. Live client-certificate handshake tests, security-group wiring and split service cutover remain pending.

## TLS secret-to-file materializer candidate

`monitoring/tls_materialize.py` provides one fixed, allow-listed profile per future task. It reads values supplied as task-injected secret environment variables, validates PEM block boundaries and sizes, writes temporary files, then atomically replaces the fixed destination files. It never prints secret content. The output directory is mode `0700`, private keys are `0400`, and certificates/CA/DH parameters are `0444`. Symlinked output directories or destinations are rejected.

The eight profile mappings are:

| Secret slot | Profile | Environment fields | Fixed output |
|---|---|---|---|
| `zabbix-web-tls` | `zabbix-web` | `NOVA_TLS_SERVER_CERT_PEM`, `NOVA_TLS_SERVER_KEY_PEM`, `NOVA_TLS_DH_PARAMETERS_PEM`, `NOVA_TLS_CLIENT_CA_PEM`, `NOVA_TLS_ZABBIX_SERVER_CA_PEM`, `NOVA_TLS_ZABBIX_WEB_CLIENT_CERT_PEM`, `NOVA_TLS_ZABBIX_WEB_CLIENT_KEY_PEM`, `NOVA_TLS_RDS_CA_PEM` | `/etc/ssl/nginx/{ssl.crt,ssl.key,dhparam.pem,client-ca.crt,zabbix-server-ca.crt,zabbix-web-client.crt,zabbix-web-client.key,rds-ca.pem}` |
| `zabbix-server-tls` | `zabbix-server` | `NOVA_TLS_SERVER_CERT_PEM`, `NOVA_TLS_SERVER_KEY_PEM`, `NOVA_TLS_CLIENT_CA_PEM`, `NOVA_TLS_RDS_CA_PEM` | `/run/zabbix/tls/{server.crt,server.key,client-ca.crt,rds-ca.pem}` |
| `grafana-zabbix-client-tls` | `grafana-zabbix-client` | `NOVA_TLS_CA_PEM`, `NOVA_TLS_CLIENT_CERT_PEM`, `NOVA_TLS_CLIENT_KEY_PEM`, `NOVA_TLS_RDS_CA_PEM` | `/run/nova/tls/grafana-zabbix/{ca.pem,client.crt,client.key,rds-ca.pem}` |
| `collector-sender-tls` | `collector-sender` | `NOVA_TLS_CA_PEM`, `NOVA_TLS_CLIENT_CERT_PEM`, `NOVA_TLS_CLIENT_KEY_PEM` | `/run/nova/tls/collector/{ca.pem,client.crt,client.key}` |
| `grafana-proxy-server-tls` | `grafana-proxy-server` | `NOVA_TLS_SERVER_CERT_PEM`, `NOVA_TLS_SERVER_KEY_PEM`, `NOVA_TLS_CLIENT_CA_PEM` | `/run/nova/tls/grafana-proxy/{server.crt,server.key,client-ca.crt}` |
| `collector-grafana-proxy-client-tls` | `collector-grafana-proxy-client` | `NOVA_TLS_CA_PEM_GRAFANA_PROXY`, `NOVA_TLS_CLIENT_CERT_PEM_GRAFANA_PROXY`, `NOVA_TLS_CLIENT_KEY_PEM_GRAFANA_PROXY` | `/run/nova/tls/grafana-client/{ca.pem,client.crt,client.key}` |
| `collector-zabbix-web-client-tls` | `collector-zabbix-web-client` | `NOVA_TLS_CA_PEM_ZABBIX_WEB`, `NOVA_TLS_CLIENT_CERT_PEM_ZABBIX_WEB`, `NOVA_TLS_CLIENT_KEY_PEM_ZABBIX_WEB` | `/run/nova/tls/zabbix-web-client/{ca.pem,client.crt,client.key}` |
| `grafana-zabbix-client-tls` (Collector bootstrap copy) | `collector-grafana-datasource-client` | `NOVA_TLS_CA_PEM_GRAFANA_DATASOURCE`, `NOVA_TLS_CLIENT_CERT_PEM_GRAFANA_DATASOURCE`, `NOVA_TLS_CLIENT_KEY_PEM_GRAFANA_DATASOURCE` | `/run/nova/tls/grafana-datasource-client/{ca.pem,client.crt,client.key}` |

The ECS execution role for each component injects only the secret slots assigned to that task. Each task runs one init container that materializes several allow-listed profiles into task-local volumes; it does not share material with another ECS task. The Collector receives a copy of the Grafana datasource client identity only because its current bootstrap sequence provisions the datasource through Grafana's API. It does not receive any server private key. No Secrets Manager values or versions are created. PEM envelope checks are not certificate-chain, hostname, validity-period or certificate/private-key pair verification; exact image startup and real mTLS handshake tests remain required before any rollout. RDS CA material is injected separately as a reviewed non-secret bundle and written as rds-ca.pem for verify-full database clients.


The materializer now accepts a comma-delimited allow-list of profiles through `NOVA_TLS_PROFILES`, allowing a single init container to populate only the fixed directories assigned to its task. Output directories and private-key files are assigned to the exact consumer UID/GID (Zabbix 1997:1995, Grafana 472:0, collector 10001:10001); proxy TLS remains root-owned for Nginx master startup. Private keys are owner-read-only (0400), public certificates are 0444, and profile directories are 0700. The task definition must mount each path as its own task-local volume and keep the init container's mounts writable while application containers mount them read-only. Root ownership is changed only by the ECS init container; isolated unit tests use temporary output paths and do not attempt privileged chown.

The Zabbix Web slot also holds its frontend client identity and Zabbix Server trust CA, while the application CA bundle for RDS is supplied separately as a reviewed non-secret value and materialized as `rds-ca.pem`. No values or versions are created here.


## Split task-definition candidate

The draft defines four isolated task definitions behind `monitoring_split_task_definitions_candidate=false`: zabbix-server, zabbix-web, grafana (plus an Nginx mTLS reverse-proxy sidecar), and collector. Each task receives its own execution role/task role and its own task-local volumes. The materializer init container runs before the application containers, writes private keys as 0400, assigns the consuming UID/GID, and application containers mount the materialized paths read-only. The service definitions, Cloud Map registrations, target-group attachments, and task launches are deliberately not part of this candidate. The existing combined ECS service remains unchanged.
