# NOVA infrastructure — close of planned engineering rounds
Date: 2026-12-03. PR #44 engineering/infra-priority-20261203. The original 21 rounds are executed, not equivalent to 21 fully accepted features. No AWS mutations, main merge or Trello changes in this round.

## Evidence before final round
- Commit 104fc337cf4d7e5448e4321953b847c4523e5380: https://github.com/joao-henrike/NOVA/actions/runs/47191410543 — 99 Python tests, 4 HTTPS tests and 10 state ownership tests passed.
- https://github.com/joao-henrike/NOVA/actions/runs/47191410579 — Terraform, Compose, workflow contracts, backend, image build/smoke, CodeQL passed. Checkov 392 pass/1 fail/11 skipped (CKV_AWS_336), candidate read-only runtime failed. The latter started all four services; logs did not identify the exact failing assertion.
- New tests and candidate changes require fresh CI. Do not claim final CI success from previous commit.

## Release gate
| Priority | Unresolved gate | Acceptance evidence |
|---|---|---|
| P0 | Monitoring runtime hardening | Fresh isolated Docker test passes, exact image writable paths and initialization validated, Fargate-specific storage/ownership test, Checkov passes without blanket suppression |
| P0 | Integration and deploy | Exact approved commit, clean CI, scope-bound OIDC, image digest evidence, review plan, no unrelated replacements |
| P0 | HTTPS and client reachability | Approved domain/cert, redirect/TLS proof, DNS on affected networks, authorized login and datasource checks |
| P0 | State ownership | Version-pinned backups, reviewed local candidate, Terraform-native isolated reconciliation and rollback; remote state writes not enabled |
| P1 | Lifecycle | Staged resume plan for unknown monitoring definitions, capacity/DB/target evidence, exact approval, recovery after interrupted operations |
| P1 | Restore | Dedicated sandbox, independently confirmed synthetic-data snapshot, approved costs, restored-data invariants, measured RTO/RPO, cleanup authorization |
| P1 | Rebuild | Separate mutation role/policy, backup and restore acceptance, controlled executor, no widening read-only role |
| P1 | Monitoring availability | Verify real metrics and absence classifications, alert delivery, external reachability; separate Grafana/Zabbix/collector services and redundancy still pending |
| P1 | FinOps | Actual CE filter compatibility, scope/freshness, durable host and backup verification, real SNS notifications, cost review |
| P1 | Credentials | Independent Grafana admin/DB/encryption lifecycle, collector service account, DB dual identities, JWT continuity, authorized rotation and rollback |
| P2 | Production | Separate root/backend and OIDC role, budget, deletion protection and independent acceptance; currently disabled |
| P2 | State DR | KMS key policy, backend migration, version recovery and regional replication; AES256 unchanged |
| P2 | Portability | Validate additional account configuration, CI retry provenance, home quota and Docker plugin discovery |

## Order of acceptance
1. Resolve static/offline and read-only candidate blockers. Verify the exact integrated commit; keep draft PR and preserve live deployment.
2. Review an authorized isolated sandbox account and budget, backend policy, state ownership and OIDC trust. No use of production/customer data.
3. Review first deployment plan and cost; authorize sandbox only. Verify real ECS, RDS, ALB, DNS/TLS and current collector data; compare from both affected client networks. Authenticated tests only via trusted TLS with synthetic accounts.
4. Repeat deployment with exact commit/digests and inspect normal no-op plan. Record evidence provenance; do not treat a JSON hash as attestation.
5. Independently approve lifecycle and isolated restore drills; verify rollback and integrity, measured recovery time and loss, and separate cleanup.
6. Reconcile actual cost and notifications, review remaining security/production blockers. Update Trello only for individually demonstrated acceptance criteria.
7. Merge/deploy to the existing environment only after separate approval and release gate review. Production deployment stays disabled until independent root and controls exist.

No blanket scanner exemption, no destructive automated rebuild, no remote state push, no credentials printed. No claim of 33/33 official infra cards or full project completion.

## Post-round 21 progress
Run 47192093708 confirms isolated Docker read-only candidate PASS and seven of eight standard jobs pass; CKV_AWS_336 remains. Offline 101/101, HTTPS 4/4, ownership 10/10. Wrapper images and optional ECS read-only profile implemented for separate sandbox review. Actual Fargate acceptance, ECR publication/digest provenance, rollout and Checkov closure remain pending. No AWS change.

## Final offline closure
Commit 009655cf4b936ab38b8abcb0ebb5816181c4cace: offline CI 47192757772 passed 103/103 Python, HTTPS 4/4 and ownership 10/10. CI 47192757797: Checkov 393 pass/0 fail/11 skipped, Trivy and Gitleaks passed; Docker wrapper declarations, writable mounts and runtime passed. The remaining security job failure was the stale mocked RDS snapshot contract. Corrected mock now asserts immutable source identity, encrypted/manual/available snapshot and no AWS operations on wrong account, with five negative snapshot scenarios. Added explicit protected-account distinction to optional Fargate profile. Static Checkov PASS does not prove runtime read-only: default stays false. No blanket scanner suppression added. Fresh CI is required. See AWS-REAL-ACCEPTANCE.md for the sequential AWS runbook; no cloud action taken here.
