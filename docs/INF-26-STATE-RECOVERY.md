# INF-26 — Legacy state recovery (review-only phase)

No AWS mutation is implemented by the new orchestrator. The historical one-time November recovery script is NOT a portable recovery path. Do not run it in a new account.

## Inventory and backup

After selecting verified account metadata, use a new private destination outside tracked files:

    make state-recovery-review ACCOUNT=<selected-account> BACKUP_DIR=<new-private-path>

The tool requires the canonical bucket and three reviewed keys, STS identity, S3 versioning, no visible Terraform lock, immutable object versions, state format v4, lineage and serial. It downloads version-pinned state backups with SHA-256 and checks versions/ETags and locks again after live inventory. A local backup contains sensitive state values: keep it private, encrypted at rest on approved storage, never commit or upload it to CI, and preserve it outside ephemeral CloudShell storage. Partial backups on failure are not approved evidence.

The manifest records state versions, hashes, serials, and lineage. The review JSON contains addresses/classifications, not raw attributes or passwords. Duplicate references include all managed types with usable IDs. Named live lookup is deliberately incomplete: unknown types, missing names, foreign VPC, named IAM roles and identity discrepancies require manual review. No unsupported resource is assumed stale or safe to forget. A missing name is not proof of deletion. The code never executes terraform import, state rm/push, apply, destroy, S3 writes, or lock deletion.

Exit 0 means no legacy managed instances were found in the inspected keys; it does not prove the entire account has no unmanaged resources. Exit 2 means review required; exit 1 means evidence failed or is incomplete.

## Future execution acceptance

Before implementing any state mutation: freeze CD/rebuild and other operators, verify exclusive access to every state, preserve the versioned backups securely, classify dependencies and shared resources, and review each proposed move/import/forget individually. An observed absence of locks is not an exclusive lease. State mutation must use a dedicated authorized role, revalidate serial/lineage/version, avoid double ownership, and reject unexpected resource changes. A second normal plan with the actual deployed variables must reconcile without unexpected replacements. Test restart/resume and rollback in isolated disposable fixtures first.

The rebuild workflow must remain disabled until these criteria and INF-28 are met. This round implements the review stage, not automatic migration or deletion.
