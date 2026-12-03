# INF-22 / 23 / 25 / 29 / 30 — Production readiness and disaster recovery

Code-only round. No AWS mutation, no production deployment, and no assumption that the dev account is a production account.

## INF-22: release contract
The offline production_review.py validates distinct development/production accounts, separate state key, exact commit and immutable image digests, budget ceiling and recovery objectives. It never approves a release or deploys. The existing root is development-only: the new RDS preconditions reject staging/prod until a separately reviewed root/backend is available. Do not remove the guard to deploy. Implement protected production GitHub Environment, exact OIDC trust and separate role, independent backend initialization, verified image provenance, reviewed plan, approvals, canary/rollback and live sandbox acceptance first.

## INF-23 / INF-29
Development remains single-AZ and retains its existing protection/retention options. The future nondev profile forces ALB/RDS deletion protection, keeps final snapshots and at least 7 days of automated backups, and defaults both databases to Multi-AZ when a separate root is authorized. Final snapshot name collisions must be reviewed before any deletion. RTO/RPO values are objectives, not measured guarantees. Test isolated snapshot/PITR recovery, application invariants, failover and failback, restore of monitoring history and dependencies. Multi-AZ is not a backup; obtain cost approval before selecting class/retention/replication.

## INF-25
Release owner records exact commit/digests, approval, budget, expected plan and rollback owner. Incident owner freezes deploys, assesses severity, preserves evidence, communicates status and restores service with approved runbook. Review costs and alarms weekly, restore drills periodically, and document exceptions and closure. Do not treat budget alarms as hard spending limits. Live notification delivery and operational assignments remain pending.

## INF-30
Bootstrap state bucket has prevent_destroy. Existing AES256 and 30-day retention remain defaults, while longer retention is supported; the KMS input is reserved but blocked until migration is approved. Do not switch existing bucket encryption without verified key ownership/policy, backend kms_key_id configuration, role permissions, versioned backups and recovery of old/new encrypted versions. The bootstrap helper does not automatically migrate existing buckets. Cross-region replication, logging and KMS policy are not implemented in this round. State protection review is metadata-only (no GetObject); it checks bucket scope, versioning, public access, encryption, ownership and retention. Exit 2 indicates partial review even when these checks pass. Use version-pinned backups from INF-26 for a later isolated restore drill. Never publish raw state or plans.

Round 13: restored literal AES256 in the existing bootstrap to keep its currently deployed encryption unchanged and remove ambiguous static analysis of the conditional KMS configuration. A nonempty KMS key now fails a precondition; KMS remains a pending separately reviewed migration, not an enabled feature. No bucket settings were applied.
