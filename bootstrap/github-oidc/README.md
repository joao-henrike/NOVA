# GitHub Actions → AWS OIDC bootstrap

This stack creates the IAM OIDC provider and a **development application-deployment role** for NOVA. It is deliberately separate from the S3 state bootstrap and the root application stack, so creating the GitHub role does not require or overwrite the root Terraform state.

## Fixed trust boundary

The role trusts only:

- GitHub repository: `joao-henrike/NOVA`
- Immutable GitHub owner ID: `133373332`
- Immutable GitHub repository ID: `1393500090`
- GitHub Environment: `development`
- OIDC audience: `sts.amazonaws.com`
- AWS account: the explicitly selected AWS account

The trusted subject is:

```text
repo:joao-henrike@133373332/NOVA@1393500090:environment:development
```

The repository was created after July 15, 2026, so its default OIDC subject contains immutable owner/repository IDs. The role must not be configured with the older name-only subject. The GitHub `development` Environment should also restrict deployment branches to `Joao`.

Configure that restriction in GitHub before using the role: open **Settings → Environments → development → Deployment branches and tags**, select **Selected branches and tags**, and allow only `Joao`. Add the `GRAFANA_ADMIN_PASSWORD` secret to this same `development` Environment. Do not leave the Environment set to all branches; the OIDC subject identifies the Environment, so the branch gate is provided by GitHub's Environment protection rules.

## Permission scope

The inline policy is designed for the existing `deploy-dev.yml` workflow and the read-only AWS validation in `extreme-validation.yml`. It grants:

- Read-only metadata access required for Terraform refresh/plan across the existing NOVA stack.
- Read/write access only to the canonical state object; delete access is limited to the S3 lock file.
- Image push access only to `cloudstart-dev-frontend` and `cloudstart-dev-backend`.
- Create/read/update access only to the three application Secrets Manager secrets.
- ECS task-definition registration and service updates only in the `cloudstart-dev` cluster.
- RunTask only for the database-bootstrap and database-migration task definitions, limited to 256 CPU units and 512 MiB with numeric IAM condition operators.
- PassRole only for the NOVA ECS task roles and only to `ecs-tasks.amazonaws.com`.
- IAM role/policy changes only for the named NOVA ECS execution roles.
- CloudWatch log-group changes only under `/ecs/cloudstart-dev/`.
- Security-group creation is restricted to CloudStart development VPCs; ingress/egress rule changes require the parent group's Project/Environment tags and use a separate tagged security-group-rule permission. Existing resource tags cannot change the Project or Environment ownership keys.
- Application Auto Scaling changes only for NOVA ECS service desired-count targets.

It does **not** grant general administrator access, broad RDS/VPC/ALB mutation, IAM user/key management, account/billing administration, or infrastructure destruction. The state-bucket bootstrap remains a separate one-time administrative operation.

## One-time apply

Use an AWS CLI identity already authorized to create IAM OIDC providers and IAM roles in account the explicitly selected AWS account. Do not paste AWS access keys or session tokens into GitHub or this repository.

From the repository root, run:

```bash
aws sts get-caller-identity
bash scripts/bootstrap-github-oidc-role.sh CREATE_GITHUB_OIDC_ROLE
```

The script verifies the AWS account, initializes and validates this stack, and looks for an existing GitHub OIDC provider. If one exists, it reads the provider and reuses its ARN as a Terraform data source; it does not import, update, or retag a shared provider. It creates the provider only if absent. It then displays the exact role plan and requires the explicit confirmation phrase before applying.

Before running the script, generate the account-specific metadata with `make account-config ACCOUNT=<12-digit-account-id>` and export the printed NOVA_CONFIG_ENV. The script checks STS and bucket ownership, keeps account-specific local state under .deploy/oidc-<account>, rejects any plan containing deletions, and requires a second account-bound interactive approval. Preserve this state securely outside ephemeral CloudShell storage. Existing legacy bootstrap state requires manual reviewed migration.

After applying, set the three printed non-secret variables in the development Environment. The script never updates GitHub settings automatically. See [CI account scope](../../docs/CI-AWS-ACCOUNT-SCOPE.md).

Also verify that the GitHub Environment `development` allows deployment from branch `Joao` only and contains the `GRAFANA_ADMIN_PASSWORD` environment secret.

## Important limitations

- The optional `enable_rebuild_review_role` creates only a read-only pre-rebuild role, never a destructive role. Keep `development-rebuild` restricted to Joao and protected by required reviewers. See the INF-28 runbook.
- The role policy is scoped to the current development resource names and state key. If the infrastructure naming convention, service list, or task sizes change, update and revalidate this policy in the same pull request.
- Terraform validation cannot prove that an AWS account's existing service-linked roles, permissions boundaries, SCPs, or organization policies permit the deployment. The first live deployment is the final permission check.
- Keep this stack's local Terraform state private. It contains IAM policy and trust configuration and must never be committed.

See [INF-28 rebuild review](../../docs/INF-28-REBUILD-REVIEW.md) for the opt-in role and manual workflow. No live rebuild is permitted by the review role.

### Optional monitoring signal permissions
The separately reviewed bootstrap variable enable_monitoring_signal_delivery defaults false. It grants PutMetricAlarm only for four exact new signal alarm ARNs with no alarm actions, filter management on the single monitoring log group, runtime log reads, and attribute writes on the tagged Grafana target group. IAM cannot distinguish individual filter names or target-group attributes within those APIs; the application guard remains required. No deletes, SNS, budget, secret or broad IAM privileges added. Verify actual IAM simulation and Terraform provider reads before enabling. References: https://docs.aws.amazon.com/service-authorization/latest/reference/list_cloudwatch.html ; https://docs.aws.amazon.com/service-authorization/latest/reference/list_logs.html ; https://docs.aws.amazon.com/service-authorization/latest/reference/list_elb-v2.html . Use a separate approved bootstrap plan; no actual policy attachment performed.
