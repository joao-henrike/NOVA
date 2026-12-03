# Development CD and rebuild account scope

INF-18 / INF-28 — configuration contract, not live AWS acceptance.

Set these Actions variables on the appropriate GitHub Environment (or reviewed repository defaults):
- EXPECTED_AWS_ACCOUNT_ID: explicit target account (12 digits).
- TF_STATE_BUCKET: cloudstart-nova-terraform-state-<account>.
- AWS_CD_ROLE_ARN: arn:aws:iam::<account>:role/cloudstart-nova-github-actions-cd (development).
- AWS_REBUILD_ROLE_ARN: arn:aws:iam::<account>:role/cloudstart-nova-github-actions-rebuild (development-rebuild).
- GRAFANA_ADMIN_PASSWORD: existing stable password, as a secret in development.

Only Joao is authorized for automated CD. Restrict BOTH Environments to Joao in GitHub Settings; require reviewers on development-rebuild. Main and engineering branches are not deployment branches. The existing immutable repository/owner OIDC subject and STS audience remain unchanged. The CD role cannot substitute for the rebuild role.

The previous destructive rebuild workflow has been replaced with a manual, read-only review. NOVA_REBUILD_REVIEW_READY must remain unset until the protected Environment and role are verified. NOVA_REBUILD_READY no longer enables any destructive workflow. Its manual confirmation includes the expected account ID. No role or environment settings are automatically created by this change.

Before enabling CD: verify environment protection, provision the scoped CD role in the selected AWS account, configure variables, verify STS and bucket ownership, then run an approved release from Joao. Do not upload plan JSON or secret values. The existing CloudShell environment is not modified.

Immutable ECR retries currently fail closed when a tag already exists; a digest/provenance-aware retry mechanism is a separate acceptance item.
