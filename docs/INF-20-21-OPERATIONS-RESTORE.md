# INF-20 / INF-21 — Shutdown, resume and snapshot restoration

Code changes only. No AWS shutdown, restore or teardown performed.

## INF-20

The existing full infrastructure controller now binds its local cache to the selected account, takes a local exclusive flock, validates plan JSON before inspecting changes, keeps plans private, writes phase markers, and supports read-only infrastructure previews (Terraform may acquire its normal state lock). Run previews using the selected, verified deployment workspace:

- make ops-shutdown-preview
- make ops-resume-preview

The actual shutdown requires account-bound approval before stopping workloads and another approval for the freshly generated network plan. The controller waits for ECS zero tasks and uses a bounded polling loop for RDS stopping. Resume checks database availability before starting workloads and runs the operational health audit before recording completion. Review the private plan attributes before each approval. The log is local evidence, not an automatic rollback or distributed lock. Freeze other operators/CI before the operation. A failed intermediate phase may leave services stopped; inspect live resources and create a fresh reviewed plan before resuming. Do not blindly replay old saved plans. Existing cache from an unbound checkout is refused; migrate only after verifying its account and source.

Stopping RDS does not eliminate storage/backup charges; it restarts automatically after seven days. ALB recreation changes its DNS name; HTTPS deployments require updating the authorized DNS mapping before public acceptance. Preserve the original image tags and credentials and review desired capacity; current resume uses configured counts, not a historical autoscaling snapshot.

## INF-21

Pre-destroy snapshots now verify exact source DbiResourceId, manual snapshot type, encryption and available state before proceeding. Existing destroy logic retains them. Missing DBs are explicitly reported; their absence is not a backup. Snapshot retention and restore costs need approval.

A separate read-only restore reviewer verifies account, snapshot, distinct isolated VPC, approved sandbox tags, empty ingress and unique target name. It produces review JSON and never calls restore/delete. Create the isolated sandbox network and budget separately during later acceptance. Do not restore over the active DB. A real restore executor, database-level schema/data checks using authorized access, RTO/RPO measurement, and controlled sandbox cleanup remain required. A successful snapshot inventory does not prove recoverability.

Before merging, run offline tests and review the known Checkov monitoring filesystem issue. Before live testing, make a durable backup of the current deployment metadata, verify budget and explicit authorization, then use a disposable sandbox rather than the operational NOVA.

## Round 15 — Explicit sandbox restore request

The executor scripts/rds_restore_execute.py uses the existing review validator and additional scope, snapshot, storage and subnet checks. Preview is the default. Required inputs: selected account, snapshot identifier, sandbox subnet group, sandbox security group, unique nova-restore target, and approved-usd (operator authorization, not a price estimate or hard limit). It uses PostgreSQL 16 encrypted manual snapshots, private db.t4g.micro, separate tagged nondefault sandbox networking, no ingress, single AZ, deletion protection. It refuses existing targets. An explicitly approved SHA-256 of the fresh plan and exact confirmation RESTORE <account> <target> are necessary for the sole restore API. Revalidation occurs immediately before execution; this is not a distributed lock. No actual restore has been performed. Source remains unchanged by this request. No automatic delete or ingress change; costs persist until separately approved cleanup. Inspect the exact target if a request times out; do not blindly retry. Database integrity, source snapshot comparison, restore duration, post-restore metadata checks, controlled cleanup and RTO/RPO acceptance remain pending. See https://docs.aws.amazon.com/cli/latest/reference/rds/restore-db-instance-from-db-snapshot.html for API semantics.

## Round 16
The lifecycle controller now captures private account-bound service capacity, application task revisions, autoscaling bounds and suspension flags after approval but before stopping workloads. Resume restores captured settings and checks capacity, refuses missing or changed evidence, preserves intentionally stopped services, and archives evidence only after checks. The guard accepts exact network-dependent ALB alarm creation/deletion and monitoring task replacement only if known container JSON changes are limited to dynamic resource inventory. Unknown container definitions (often on resume) fail closed; a staged network plan is still required. Plan files are hashed and verified before apply. This is not a distributed lock or signature. No live operation. If shutdown fails after capture, keep the evidence and review live state rather than overwrite it. Existing snapshots from earlier shutdowns are not automatically generated. DNS/HTTPS, actual recovery and CI remain unverified.

Round 21: restore requests now require explicit Project=NOVA and DataClassification=synthetic-test-only snapshot tags; the operator must independently confirm classification before use. A tag does not prove contents. Existing ordinary snapshots are not automatically eligible. No tagging, restoration or other AWS change was executed. State candidate preparation preserves unrelated empty resource records. Unknown nonpermitted service/task fields block lifecycle plans.
