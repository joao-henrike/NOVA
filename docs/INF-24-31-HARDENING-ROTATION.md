# INF-24 / INF-31 — Hardening and credential rotation

Round 10, code-only changes. No AWS deployment or credential rotation.

## Container hardening
The PostgreSQL one-shot Grafana initializer and Python monitoring bootstrap now use read-only roots and distinct task-local writable /tmp mounts. Python bytecode writes are disabled, and psql history is redirected. Existing Zabbix server/web and Grafana container images still require runtime verification of writable configuration/plugin/data directories and permissions. Do not enable read-only roots for those three blindly or mount an empty directory over packaged configuration. Checkov CKV_AWS_336 is not suppressed; the full finding can remain until all containers are safely hardened. Test successful init, health, plugin install, collector marker and restart in an isolated sandbox.

CI produces separate frontend/backend CycloneDX SBOMs after existing vulnerability scans, validates their structure, and uploads commit-bound hashes. This is evidence for local CI-built images, not proof of deployed image provenance. Signing, immutable digest promotion and verification of third-party monitoring images remain pending. Do not use an SBOM as a substitute for vulnerability scanning.

## Credential scope
Provisioning verifies the selected AWS account, exact secret name/ARN and local deployment scope before accessing or updating values. Existing unbound cache requires reviewed migration or a new checkout. Never output secret payloads in logs. The rotation review uses DescribeSecret metadata only; it reports unresolved AWSPENDING, ambiguous AWSCURRENT, scheduled deletion and rotation configuration. It never reads values, stages new versions or changes database roles. A successful metadata inspection is not approval to rotate.

## Rotation implementation sequence
- PostgreSQL runtime: design separate alternating runtime identities with the same least-privilege DML grants; create a pending credential, prove isolated DB connectivity and authorized queries, deploy test-only tasks, promote only after health and business checks, then retire the former identity after rollback window. Never give the runtime migration or master privileges.
- PostgreSQL migrator: separate maintenance window; verify DDL rights without granting application runtime access; no concurrent migrations. Test migration and rollback in sandbox.
- JWT signing: currently a single signing key; changing it invalidates existing sessions. Implement key identifiers and bounded previous verification-key support before automated rotation. OAuth client secrets/private keys use provider-specific authorization and independent expiry/revocation. Never combine an automatic JWT change with OAuth changes.
- Grafana: admin password, PostgreSQL password and encryption key have different lifecycles. Do not overwrite the encryption key or derive a new one during routine password rotation. Prove existing encrypted datasource readability, preserve database credentials and test recovery. RDS-managed master secrets have separate AWS-managed rotation.
- Each executor must verify versions, prevent concurrent rotation, maintain rollback evidence, test with sandbox data, require explicit authorization for changes, and never log values. Automatic rotation executors and schedules are not yet implemented.

Run make secret-rotation-review ACCOUNT=<selected-account> only in the later AWS testing phase. Exit 1 blocked, exit 2 review required. No secret values are returned.

## Round 13 — Runtime candidate and narrower review IAM

The CI-only Docker candidate uses read-only roots for Zabbix server/web and Grafana with explicit named writable volumes, running against disposable local PostgreSQL. It checks HTTP/API health, plugin availability, container read-only/running/restart state and database schema existence. It never contacts AWS. It is intentionally not a Fargate configuration: Docker volume copy-up behavior, image-owned configuration paths and POSIX ownership still need verification for the exact ECS images. The candidate may fail; fix observed paths before translating to ECS. Grafana's documented data directory is /var/lib/grafana; Zabbix recommends component-specific allowed volumes (https://grafana.com/docs/grafana/latest/setup-grafana/configure-docker/ and https://www.zabbix.com/documentation/7.4/en/manual/installation/containers). No scanner exemption is added.

Review role restrictable reads now use named NOVA resources, with explicit denies for other resources. Unknown legacy names may fail closed; do not widen permissions automatically. ELB name discovery retains wildcard describe scope. Actual IAM policy simulation remains pending.
