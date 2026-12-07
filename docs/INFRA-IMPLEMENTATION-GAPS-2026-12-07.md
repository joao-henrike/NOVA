# NOVA infrastructure — remaining implementation and acceptance inventory
Date: 2026-12-07. Based on 33 infrastructure cards, PR #44 and source code of predecessor 47462e578ca91e69828e53ace2cda1e86fb9c2fd. Prior CI all eight jobs PASS; 103 offline, 4 HTTPS, 10 state ownership; Checkov 393 PASS, 0 FAIL, 11 SKIP. No live AWS validation in this branch. All 18 remaining Trello infrastructure cards are open.

| Card | Implemented but not accepted live | Remaining creation or integration |
|---|---|---|
| INF-16 | Account scope, ownership review, read-only report | Full private saved-plan review with deployed variables and canonical state evidence |
| INF-17 | Guarded deploy, smoke, runtime checks | Approved integrated release path, exact plan approval, image provenance, complete acceptance |
| INF-18 | OIDC scope and trust/bootstrap | Exact signal IAM policy, real role/Environment, immutable digest provenance and repeat CD |
| INF-19 | ACM preflight, listener move, redirects, cookies | Integrate separately approved TLS plan, domain/cert/DNS and rollback |
| INF-20 | Phase journal, capacity snapshot, preview/guard | Staged network resume, restart recovery and attribute-safe plan, restore stable service |
| INF-21 | Verified snapshots, scoped restore request | Strict network isolation and source classification, SQL invariants, restore polling, cleanup |
| INF-22 | Offline production manifest | Independent root/backend/CD role/pipeline, artifact promotion and rollback |
| INF-23 | DR inventory and reported RTO/RPO validator | Real recovery orchestration, measured evidence, Multi-AZ/failover approved architecture |
| INF-24 | SBOM CI, wrappers, optional read-only task | ECR wrapper build/publish, exact digest binding, runtime Fargate acceptance, review 11 skips, selected edge controls |
| INF-25 | FinOps and incident runbooks | Persistent scheduled host, governance and escalation, real delivery and billing |
| INF-26 | Version-pinned backup, local candidate, local rollback | Terraform-native isolated state rehearsal, controlled migration/resume, lock consumer review |
| INF-27 | Read-only preflight/postdeploy evidence | Protected end-to-end sandbox workflow with explicit phase gates |
| INF-28 | Read-only rebuild review role/workflow | Real Environment/role and trust verification, separately scoped rebuild execution if requested |
| INF-29 | Nondev deletion protection and retention guard | Separate nondev root, negative delete acceptance |
| INF-30 | AES256, versioning, retention, TLS policy audit | KMS key policy and reviewed migration, logging, replication, rollback and restore |
| INF-31 | Metadata/consumer version audits, unsafe recovery retired | Dual DB credentials, JWT rollover, OAuth rotation, session continuity and rollback |
| INF-32 | Documentation/runbook/matrix | Verify actual config/branch/revisions, generated docs or equivalent drift tests |
| INF-33 | CE scoped cache, backup, optional budget | Scope/coverage real, durable scheduler, SNS policy/subscription and delivery |

## Cross-cutting integration gaps
- Default deploy guard lacked new filter/alarm and cross-zone address contracts. Implemented narrow no-SNS contract in current change; real provider plan compatibility not proven. Existing CD role lacks CloudWatch writes and target group attribute update, do not grant wildcard admin. Optional budget and HTTPS remain separate approved plans. Existing baseline guard permits arbitrary create and certain address-only updates; review before first deployment.
- deploy.sh is restricted to main/Joao/TESTE1; engineering branch remains draft. It may provision secrets and apply automatically after guards. A protected exact-commit review path and saved plan approval are still needed; do not treat deploy.sh as read-only or run it blindly. Defaults in config/dev.tfvars contain historical tags and deploy_application=false.
- Digest provenance: immutable tag name alone does not prove image/commit binding. Monitoring wrapper vars in dev.tfvars override environment TF_VAR values; integrate explicit reviewed sandbox overrides. Fargate profile optional; Checkov PASS is not proof of runtime read-only.
- Collector event schema inspected: event and counters are top level and match acceptance parser. Still need current-stream and real data verification, duration/cadence alignment, degradation vs failure distinction, all 61 dashboards.
- Monitoring dependencies MON-10/14/15/16/17/18/19: real SNS and OOM escalation, independent services/Grafana HA, independent credentials and verified RDS TLS, scheduled external probes, ALB access logs/VPC Flow Logs, deeper RDS telemetry, archive/KMS. These are not included in 33 infrastructure cards but affect architecture.
- Do not include new backend business functionality as infrastructure closure. No remote state push, destructive rebuild, credential rotation or production enablement without separately authorized and tested controls.

## Sequence for remaining code
1. Release safety: plan contracts, reviewed commit + immutable artifacts, dedicated approved release path and IAM least privilege.
2. Sandbox ECR wrappers, explicit Terraform overrides, complete real acceptance workflow and phase evidence.
3. Lifecycle staged plans, restore and data-integrity validation, local/remote state recovery contracts and rollback.
4. FinOps scheduler, SNS delivery, external probes, alarm cadence, audit and operational governance.
5. Isolated staging/production root/backend and CD, deletion protection, DR, KMS, log/flow controls and secret rotation. Separate optional features by approved budget; no implicit production deployment.
6. Full CI, review actual AWS baseline, plan/approve scoped changes, deploy isolated sandbox first, then authorized operating-account rollout. One integrated release is not one unreviewed apply.

## Release implementation follow-up
Predecessor dac7564 verified CI 47895389277 all eight jobs pass; offline run 47895389271 109 Python +4 HTTPS +10 state ownership. Added release_review.py: exact commit, canonical state version, private existing input file, exact secret metadata, immutable ECR lookup, fresh normal plan, application guard and hashed local evidence. It never provisions credentials/images or applies; Terraform uses a transient state lock and can read sensitive state. Existing dev only; optional budget/monitoring overrides excluded until separate integration. The plan is not approval, and observed ECR digests do not prove image provenance. Use make release-review ACCOUNT=... COMMIT=... INPUTS=... EVIDENCE_DIR=.deploy/new-review. Input is a 0600 JSON object containing existing grafana_admin_password, frontend_image_tag, backend_image_tag, db_runtime_secret_arn, db_migrator_secret_arn, backend_auth_secret_arn and optional paired acm_certificate_arn/alb_domain_name; never commit it. Private plan artifacts remain sensitive; destroy locally after review. Manual deploy now requires TTY before any mutations, then explicit approval of exact saved baseline/application plan SHA-256 and unchanged scope/checkout. Earlier bootstrap, image publication and secret provisioning in deploy.sh still precede plan approval; use review-only first. Remote CD exact-plan approval and artifact provenance remain pending. Optional IAM policy scoped to four alarm ARNs (no action targets), one monitoring log group and the tagged Grafana target group; no deletes or policy changes applied. IAM simulation/live provider compatibility and SNS/budget permissions remain pending. No AWS or main changes.
