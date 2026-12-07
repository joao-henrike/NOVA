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


## Round 14: offline duplicate reconciliation and rollback rehearsal

The new state_recovery_local.py takes private backups from the inventory tool, with externally recorded SHA-256 values for manifest.json and review.json. It operates ONLY on local copies; there is no AWS CLI or Terraform invocation. Use a private directory on approved encrypted storage. Never use raw state in GitHub Actions; CI uses synthetic fixtures.

The explicit operations JSON is a list of objects containing state (legacy key), address (exact source resource instance), and canonical_address (exact destination already managed by canonical state). Only a reviewed DUPLICATE_CANONICAL_REFERENCE with one canonical address is supported. The resource must be in the stable-ID allowlist, with identical instance payload, schema and provider. Unknown types, outputs, dependencies, ambiguous references and mismatch are rejected. The tool does not transfer legacy-only resources or resolve missing resources.

Run the CLI with --account, prepare, --backup, --output, --manifest-sha256, --review-sha256 and --operations. It creates a NEW private transaction directory containing original bytes, candidate states and a hashed transaction manifest. Canonical is byte-for-byte unchanged; changed legacy serials are incremented. No original backup is modified. A COMPLETE marker is written last; incomplete directories cannot be verified. Record transaction_sha256 outside that directory. The verify subcommand requires --transaction and --transaction-sha256. The rollback subcommand additionally requires a new --output and copies original bytes into it after verification. This is rollback of the LOCAL rehearsal only, not a remote rollback. Repeated prepare/rollback refuses an existing destination. Do not use these candidate or restored files with state push; their provider schema and live resource consistency have not been verified.

Remaining before remote execution: immutable evidence provenance, dependency and provider compatibility validation, approved exclusive distributed maintenance window, reviewed Terraform-native migration strategy, protected role, serial/lineage/version recheck, recovery from partial multi-state transactions and normal plan in an isolated sandbox. There is no atomic transaction across remote state objects; no remote mutation path is enabled. The preceding Checkov failure CKV_AWS_336 also remains a merge blocker.

## Native local rehearsal
state_recovery_native.py verifies the prior completed transaction and every original/candidate hash. In a fresh local temporary directory, with no inherited AWS/TF credentials or backend/provider config, it runs Terraform 1.16.4+ (within 1.16) state list, state rm -dry-run and state rm against a working COPY only. Exact removed instance addresses must match the reviewed candidate; all retained payloads, lineage, outputs and metadata (except serialization order, serial and Terraform version) must match. Canonical remains byte-identical. No init, refresh, push, import or cloud calls. The report deliberately does not claim provider schema or live plan validation. Use --account --transaction --transaction-sha256 --output (new private path). Only semantic helper tests are automated in this change; native execution requires an installed Terraform binary and valid synthetic or approved state transaction. Remote reconciliation, maintenance lease, partial multi-state recovery and final approval remain separate gaps.

Follow-up: added mandatory synthetic Terraform-native state removal test to the Terraform CI job, using an empty local working directory and no remote state/provider. Fixed a lifecycle shell regression that inadvertently removed shutdown and database startup helpers; strengthened shell contract to require all five functions and exact approval for all three lifecycle plans. Offline predecessor 126 tests passed; fresh CI required. No real AWS state modified.
