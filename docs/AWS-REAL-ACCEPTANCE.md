# NOVA — AWS real acceptance (sequential release gates)
Date 2026-12-03. PR #44, engineering/infra-priority-20261203. Execute only after checking the exact final commit and completed CI. The existing operating account is protected; no apply, secret rotation, state push, shutdown or destroy during read-only phase. Use authorized temporary least-privilege credentials. No production/customer data in test environments. Every resource-creating phase requires explicit cost and scope approval. A budget alert is not a hard cap.

## Phase 0 — CI and scope
- Confirm exact commit, clean checkout and all jobs completed; inspect skipped rules (11 Checkov skips on prior run), SBOM output and negative tests. Keep PR draft while blocked.
- Use separate checkout on adequate disk (CloudShell home quota is limited); do not reuse old .deploy or state cache. Existing branch restrictions in deploy.sh intentionally prevent deploy from this engineering branch. Establish a reviewed authorized release path before any apply; do not bypass it.
- Generate account metadata with make account-config ACCOUNT=<verified-account>; export NOVA_CONFIG_ENV as printed. Explicitly verify STS account and us-east-1 before every phase. Do not use root credentials.
- Do not publish raw Terraform plan/state, passwords, tokens or credential files.

## Phase 1 — Existing environment, read-only
- make infra-audit (private evidence; state ownership audit reads sensitive state locally, not metadata-only; never upload raw state); inspect report, expected partial until plan and authenticated tests.
- python3 scripts/state_protection_review.py --account <verified-account>
- python3 scripts/secret_rotation_review.py --account <verified-account>
- make rotation-readiness ACCOUNT=<verified-account>
- make dr-review ACCOUNT=<verified-account> RPO_MINUTES=<approved-objective> RETENTION_DAYS=<approved-minimum>
- Inspect ECS service revisions/counts/deployments, task health including init exit and collector event freshness, ALB targets/listeners/security groups and subnet routes, RDS encryption/private access/backups, CloudWatch alarms and actual costs. Keep evidence of before state. The scripts may return exit 2 for partial; do not translate this to PASS. Read-only audit does not require running deploy.sh.
- DNS and per-address Grafana probe from both affected client networks, no credentials over HTTP; python3 scripts/grafana_external_probe.py --alb <verified-alb-dns> [--domain <approved-https-host>]. Verify browser and network behavior independently.
- Initialize a separate private Terraform data directory against the verified canonical backend, only after state ownership review. Use exact existing image tags/digests and required secret references from authorized local configuration (no values printed). Normal refresh plan, saved privately, review managed changes. No apply. If unknown credentials or conflicting state, stop and investigate; never generate replacement credentials as a read-only test.

## Phase 2 — Dedicated sandbox preflight
- Distinct authorized account, approved budget, confirmed SNS topic policy/subscription, independently protected backend, no production data. Verify IAM/OIDC subject and scope; do not grant broad admin for tests.
- Use scripts/sandbox_acceptance.py --phase preflight --sandbox-account <sandbox> --protected-account <operating> --budget-name <budget> --max-usd <approved> --evidence-dir <new-private-directory>. Review WARN/SKIP, stop on FAIL. Separate authorization for any missing bootstrap/budget setup.
- Confirm ECR immutable tags, exact artifact digests and provenance, private networking, planned resources and cost. Review allowed plan changes before execution. No auto-approved production operations.
- Build reviewed read-only wrapper images from monitoring/Dockerfile.readonly; publish only to approved sandbox ECR repositories after cost/permission approval. Check execution-role pull access and actual image architecture. Use digest refs, monitoring_readonly_candidate=true and monitoring_protected_account_id set to operating account. Fargate copy-up ownership/paths, init and restart checks are mandatory; Docker success is insufficient. Do not enable on operational account.

## Phase 3 — Sandbox first deploy and functional acceptance
- Review and separately approve first deployment plan and exact commit; implement approved deployment route for branch (currently restricted); execute only in sandbox. Record resources/digests, deployment timeline, one-shot DB bootstrap/migrations, target registration and health.
- Verify frontend/backend routes, unauthenticated 401, trusted HTTPS, authenticated synthetic users and database invariants. Test OAuth only with authorized sandbox provider credentials. Never send credentials through HTTP.
- Verify Grafana/PostgreSQL persistent data, Zabbix API/schema, actual CloudWatch data timestamps and missing/stale classifications, datasource queries and dashboard coverage. Test collector interruption and independent alarms in sandbox. Review singleton vs future separation and Grafana redundancy; not yet implemented.
- Run sandbox_acceptance.py --phase postdeploy with same scope and new evidence directory; include approved HTTPS domain if configured. Verify report/hash, manually verify data and authenticated functionality; no full PASS while SKIPs remain.

## Phase 4 — Idempotence, scale and recovery
- Redeploy same approved artifact and inspect normal no-op plan. Record evidence of no unintended replacements, credential stability, unchanged persisted records. Resolve immutable image retry/provenance gaps before approving repeat CD.
- Bounded synthetic load in authorized sandbox; observe ECS scaling, ALB healthy targets, latency, DB connections and alarms. No uncontrolled load or production tests.
- Review shutdown and resume previews; staged resume for unknown task JSON still unimplemented. Do not execute lifecycle until plan checks, costs and recovery path independently approved. Capture service capacity and RDS status; verify exact restoration and repeated safe cycles.
- Review isolated RDS restoration using independently confirmed synthetic-test-only snapshot, matching account/identity, isolated private networking and explicit cost/plan approval. Test restored schema/data/Grafana invariants before separate cleanup. No copying production data.
- State recovery: version-pinned backups, local candidate and rollback copy, Terraform-native isolated validation. Remote writes/rebuild executor not implemented/authorized. Do not run state push or destructive rebuild. Implement from evidence under separate review.
- DR: record failure/recovered-data/verified-service timestamps, verify actual RTO/RPO and integrity. Recovery-drill manifest is self-reported, not attestation.

## Phase 5 — Security, cost, release
- Verify real Cost Explorer linked account compatibility, actual bills/coverage, durable private SQLite backup/verification and scheduler host, real SNS delivery. No implicit spending cap or automatic shutdown.
- Review IAM permissions, OIDC actual trust and scoped access, TLS and secret references. Coordinate DB/JWT/Grafana rotation only after missing dual-credential/session continuity code is finished and separately reviewed; never overwrite Grafana storage key. Verify rollback with synthetic users.
- Separate production root/backend, deployment role, KMS migration, replication, Grafana HA and controlled rebuild remain implementation gaps, not just tests. Prioritize based on actual findings. Do not deploy production or migrate existing KMS/state until approved.
- Only then review merge and operating-account deployment as separate decision, with backups and rollback. Update each Trello card only after its acceptance criteria have evidence.

## Evidence required per phase
Record exact commit, account/region (redact when externally shared), UTC, commands/checks, status PASS/WARN/FAIL/SKIP, image digests, sanitized output, evidence checksum, decision and operator approval. Keep raw credentials, state, plan and customer data private. Do not mark partial checks accepted. Stop on account mismatch, unsafe plan, unhealthy target, data loss, or cost uncertainty.

## Fresh sandbox rebuild gate
Before first baseline apply, run scripts/sandbox_rebuild_gate.py with --account, --protected-account, --commit, --preflight (private report.json), --preflight-sha256, --budget-name, --max-usd, --plan (private saved baseline plan, with initialized local provider schemas). It verifies scope, fresh preflight, budget, empty managed state across the three reviewed keys, absence of locks, and complete create-only baseline plan decoded from the exact binary. It returns exit 2 REVIEW_REQUIRED, not permission to apply; the plan backend provenance and resource inventory must still be independently reviewed. No destructive rebuild or automatic apply. Existing-resource rebuild remains a separate blocked operation.
