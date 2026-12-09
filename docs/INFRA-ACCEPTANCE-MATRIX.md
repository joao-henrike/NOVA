# NOVA infrastructure acceptance matrix — 2026-12-03

Scope: PR #44, engineering/infra-priority-20261203. Source: official NOVA Trello infrastructure list (33 cards), code on this branch and CI evidence. No Trello mutations. No AWS deployment or merge in these rounds. Implementation is not live acceptance.

## Official historical completed cards (15)
INF-01 base AWS, INF-02 VPC, INF-03 routing, INF-04 security groups, INF-05 ALB, INF-06 ECS/autoscaling, INF-07 ECR, INF-08 RDS, INF-09 remote state, INF-10 IAM/secrets, INF-11 deploy, INF-12 CI/security, INF-13 dev CD/rebuild, INF-14 Ops/teardown, INF-15 documentation. Historical completion is not regression evidence; INF-13 destructive rebuild has intentionally been replaced with read-only review pending safe execution.

## Remaining official cards (18)

| Card | Branch work / evidence | Residual acceptance |
|---|---|---|
| INF-16 | Account metadata, ownership audit, versioned state review; operator reported normal plan with no changes on deployed baseline | Record dated baseline evidence; repeat on integrated commit |
| INF-17 | Operational baseline reported healthy; read-only audit | Repeat integrated deploy and authenticated checks |
| INF-18 | Explicit account OIDC/CD, account-scoped bootstrap | Actual trust, role, Environment and approved CD; CI retry provenance |
| INF-19 | HTTPS listener migration, ACM preflight, secure cookies, plan guard | Domain/ACM/DNS/OAuth, migration, rollback and sessions |
| INF-20 | Guarded shutdown/resume, preview, phases | Dependency-aware guard for alarm/collector changes, capacity recovery, lifecycle test |
| INF-21 | Verified encrypted snapshots, restore review | Restore executor, data checks, rollback and sandbox cleanup |
| INF-22 | Offline release manifest validation | Separate root/backend, protected production role and CD executor |
| INF-23 | Future Multi-AZ profile, retention and DR design | Restore/PITR, failover tests, measured RTO/RPO |
| INF-24 | Partial container hardening, CI SBOM | CKV_AWS_336, Grafana/Zabbix compatibility, digest provenance/signing, edge hardening review |
| INF-25 | Governance and FinOps runbook | Approved owners, escalation, alert delivery, incident exercise |
| INF-26 | Version-pinned backups, dry-run conflict review | Controlled migration/rollback and restart acceptance; no automatic state mutations |
| INF-27 | Read-only sandbox preflight/health checks, mock fixtures | Orchestrated deploy twice, normal plan provenance, lifecycle and data checks |
| INF-28 | Isolated read-only rebuild role | Separate mutation policy and executor, OIDC and IAM acceptance |
| INF-29 | Future nondev deletion protection and final snapshots; dev unchanged | Independent nondev root and verified negative plan tests |
| INF-30 | State prevent_destroy, AES256, retention, metadata audit; KMS blocked | Key permissions, backend migration, logs/replication and isolated restore |
| INF-31 | Scope guards and rotation metadata review | Credential lifecycle executors, JWT rollover, coordinated DB rotation and revocation |
| INF-32 | Documentation reconciliation and acceptance matrix | Complete remaining historical references and validate config drift after integration |
| INF-33 | Pricing SKU matching, budget review, unknown-cost handling | Real CE/SKU results, durable collection, actual alerts and delivery |

## Confirmed preceding CI
Commit 568964076a632875edd3ef9fad19e3b0bb5ed2af:
- Offline tests: 56/56, AWS CI scope tests, HTTPS 4/4, state ownership 10/10 (run 47162405169).
- Standard CI (run 47162405443): Terraform static, Compose, workflow contracts, backend, image runtime and CodeQL passed; Security Scans failed at Checkov. Do not mark entire CI green. No live AWS execution.
- New commit results must be checked independently.

## Integration policy
1. Keep PR draft; no merge, apply, shutdown, destroy or cloud credential rotation while blockers remain.
2. Complete known implementation gaps, verify no regressions in static/offline tests, resolve Checkov without a blanket exemption, review secrets/plan handling, CI scripts and account scope.
3. Review exact integrated commit in isolated authorized sandbox with budget. Require real evidence for OIDC, TLS, DB, lifecycle, restore and no-op repeat plan. No production rollout until independent production root and controls are implemented.
4. Update Trello only after evidence matches individual acceptance criteria. All 18 cards remain officially open at time of review; no claim of 33/33 completion.

## Additional known limitations
Portability is currently restricted to us-east-1 and canonical account bucket naming. The deployment temporary directory is unique and private and local deploy/operations share a lock; this does not serialize independent checkouts or CI. Existing unbound caches need review or a fresh checkout. CloudShell home disk constraints, Docker plugin discovery and durable FinOps collection remain to be addressed. Never publish credentials, raw state or plan JSON.

## Round 13 addendum
Latest completed standard CI for 5831133 (run 47168867009): six jobs passed; Security Scans failed with CKV_AWS_356 (review IAM), CKV_AWS_336 (monitoring task) and CKV_AWS_19 (bootstrap S3 encryption). Offline run 47168866906 passed. Round 13 narrows the review IAM and restores explicit AES256 (KMS migration input blocked); it adds a disposable Docker read-only compatibility candidate, not an accepted ECS change. Do not treat any finding as resolved until new CI confirms it.


## Round 14 addendum
Round 13 standard CI 47169689823: Checkov 388 passed / 1 failed / 11 skipped. CKV_AWS_356 and CKV_AWS_19 no longer reported; CKV_AWS_336 remains. Monitoring read-only compatibility candidate failed. Offline tests passed. Round 14 adds a local-only duplicate reconciliation executor with evidence hash checks, private candidate states, completion marker and byte-preserving rollback copies. Remote migration, legacy-only resources and remote rollback are NOT implemented or approved.

## Monitoring reliability follow-up (between rounds 14 and 15)
User's live diagnostic confirms Grafana healthy, database OK, one invalid password event followed by successful admin datasource access, twelve error-free collector cycles and incomplete coverage. See [monitoring reliability](MONITORING-RELIABILITY-2026-12-03.md). Adds structured coverage/freshness, independent alarms and recent verification. No live apply or assertion of complete MON acceptance. Round 14 offline CI confirmed 64/64 tests. Checkov and candidate compatibility remain outstanding.

## Round 15 addendum
Added explicitly approved sandbox RDS restore request with preview hash and revalidation; data checks and live acceptance remain pending. Explicit Grafana cross-zone and independent per-address public probe added. No AWS writes. Previous monitoring follow-up CI: offline passed, Terraform/Compose/backend/CodeQL/workflow/build passed, monitoring compatibility and Checkov failed.

## Round 16 addendum
Round 15 offline CI: 71/71 tests, HTTPS 4/4, state ownership 10/10. Capacity snapshot, restore checks, known monitoring/ALB dependency guard and saved-plan hashes added. Unknown monitoring JSON remains a blocker for resume; destructive rebuild remains disabled. No live AWS mutation.

## Round 17 addendum
Round 16 offline 77/77; HTTPS 4/4, state ownership 10/10. Standard CI six successful jobs; Checkov and monitoring read-only candidate failed. Integrated acceptance now checks clean commit, backend security, monitoring container health and latest structured collector event, public routes and per-address Grafana health, optional private hashed plan content, sanitized hashed report. Authenticated workflow, repeated deployment provenance, lifecycle/restore data, teardown and final cost still SKIP. No live execution.

## Round 18 addendum
Round 17 offline CI 82/82 plus HTTPS 4/4 and state ownership 10/10. Added explicit linked-account CE scope, preservation of partial/legacy billing, one-shot locked durable-host collection, SQLite consistent backup/verify and optional monthly AWS Budgets SNS alerts (disabled by default). Real CE compatibility, scheduler provisioning, notification delivery and CUR reconciliation remain pending. No AWS writes.

## Round 19 addendum
Round 18 offline 86/86, HTTPS 4/4 and state ownership 10/10. Terraform format failed for finops_budget.tf; spacing corrected from exact CI diff. Checkov 392 pass/1 fail/11 skipped; monitoring compatibility remains failed. Added metadata-only rotation readiness and retired unsafe legacy recovery mutations; no credential rotation or AWS calls performed. Live consumer review, dual credentials, session continuity, secret promotion and rollback remain pending.

## Round 20 addendum
Round 19 offline 91/91, HTTPS 4/4, ownership 10/10; Terraform static restored to PASS. Checkov and monitoring read-only compatibility remain blocked. Added bucket region/TLS/retention scope checks, read-only RDS recovery inventory and offline reported RTO/RPO drill contract. No state reads, AWS mutation, restore drill, production root or release approval. Production deployment remains disabled.

## Round 21 addendum
Round 20 offline run 47191410543: 99/99 Python, HTTPS 4/4, ownership 10/10. Standard CI 47191410579: six jobs passed; Checkov 392 pass/1 fail/11 skipped (CKV_AWS_336); Docker read-only candidate started four services but failed without a precise stage. Round 21 adds independent bounded readiness checks, stage diagnostics and classified log counters, fixes preservation of unrelated empty state resources, blocks unknown nonpermitted service/monitoring plan fields, and requires an explicitly reviewed synthetic-test-only snapshot tag for restore requests. Tags are operator assertions, not data classification proof. No AWS mutation. See FINAL-INFRA-REVIEW-2026-12-03.md for consolidated gates. Rounds executed is not percentage of functionality accepted.

## Post-round 21 — hardening closure work
Round 21 CI 101/101 Python and Docker read-only candidate PASS. Checkov remains 392/1/11. Added explicit image VOLUME declarations, wrapper build and mount contract checks, optional ECS profile with exact volume paths and same-account digest guard. Existing profile unchanged. No live Fargate proof or scanner closure.

## Final offline closure
Prior CI 47192757797 Checkov 393/0/11, Trivy/Gitleaks and wrapper candidate PASS; stale mock contract failed. Offline 103/103, HTTPS 4/4, ownership 10/10. Updated snapshot mock and negative scenarios, separate protected-account candidate guard. Final CI must be checked independently. AWS runtime verification and unresolved implementations explicitly remain open; see AWS-REAL-ACCEPTANCE.md.

## Integration closure — 2026-12-07
Verified predecessor 47462e5 CI 47194375952: all eight jobs passed; offline 103 tests, HTTPS 4 and state ownership 10; Checkov 393/0/11. New signal-plan guard supports exact default no-SNS monitoring filter/alarm creations/updates and Grafana cross-zone-only update, rejects unknown protected attributes, arbitrary SNS delivery, changed thresholds and replacement. Budget and HTTPS still require separate plans. IAM CD role does not yet include CloudWatch signal creation; do not widen or bypass without separately reviewed permission changes. New tests require fresh CI and real provider plan JSON compatibility. No AWS apply.
