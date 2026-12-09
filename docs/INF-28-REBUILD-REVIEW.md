# INF-28 — Isolated pre-rebuild review role

This is a deliberately non-destructive stage of the rebuild implementation. The former destructive workflow is replaced by a protected manual review workflow. It cannot destroy or recreate the infrastructure.

## Code contract

- Default opt-out: enable_rebuild_review_role=false. Explicitly select true when reviewing the OIDC bootstrap plan. Keep the same setting on later bootstrap invocations if the role is already managed; the bootstrap refuses plans with deletions.
- Separate role name cloudstart-nova-github-actions-rebuild, exact repository immutable OIDC subject for development-rebuild, audience sts.amazonaws.com, no fallback to the CD role.
- Only the named state bucket and canonical/legacy objects and locks are readable, including exact S3 versions. Bucket listing is needed to distinguish missing objects from denied reads. The dedicated bucket's key names are visible to the role.
- Metadata calls are read-only. Some AWS Describe calls require wildcard resource scope. No secret values API permission, no state writes, no lock creation/deletion, no IAM mutation, no role chaining, no resource creation/destruction. An explicit Deny rejects actions outside the allowed read list and reads of other S3 objects/buckets.
- State files may contain secrets. GitHub runner files are private and ephemeral; no raw state or plan is uploaded or printed. This is inventory evidence only, not a durable disaster-recovery backup. The runner does not execute Terraform.
- Only Joao, workflow_dispatch, exact commit checkout, environment development-rebuild, concurrency shared with CD, account-bound confirmation and short session. Require approved GitHub Environment protection before enabling the review variable.

## Later AWS acceptance (not executed in this round)

Review the optional role plan using the account-scoped OIDC bootstrap. Verify the environment deployment branch restriction and required reviewers, configure the three non-secret variables EXPECTED_AWS_ACCOUNT_ID, TF_STATE_BUCKET, AWS_REBUILD_ROLE_ARN in development-rebuild. Do not set NOVA_REBUILD_REVIEW_READY until those controls have been verified. Test allowed reads and policy simulation for denied mutations in an authorized sandbox. No AWS or GitHub settings are updated by this commit.

For the eventual manual review workflow, confirmation is REBUILD REVIEW followed by the configured account ID. Exit 0 means no legacy instances in the inspected keys; exit 2 means manual review needed. Neither authorizes a rebuild.

A destructive rebuild executor remains unimplemented. Before introducing one, complete INF-26 migration/rollback, INF-21 restore and INF-27 sandbox acceptance. Derive a separate constrained mutation policy from an approved resource/action contract and verify it independently; do not widen this review role or use the CD role for destruction. Preserve the stable AWS deployment until all code is integrated and reviewed.

Round 16: lifecycle capacity and dependency-aware plan guard added. Destructive rebuild remains disabled pending remote state reconciliation, RDS restored data validation, separate mutation role and isolated acceptance. No preview authorizes rebuild.
