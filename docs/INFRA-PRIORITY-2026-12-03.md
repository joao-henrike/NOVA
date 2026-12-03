# NOVA — infrastructure priority delivery, 2026-12-03

This branch is for review, not deployment. AWS resources and main are unchanged.
## First slice: INF-34/35/36 (proposed), INF-16/17 support, INF-38 (proposed)
- Account-bound local metadata, selected explicitly via NOVA_CONFIG_ENV; STS identity still checked. Only us-east-1 supported. No credential copies or persisted AWS keys.
- Main deploy, DB credentials, inventory/teardown, Ops, healthcheck, metrics and cloud state ownership audit can consume the selected file.
- Healthcheck distinguishes successful Grafana one-shot init from a failed container.
- FinOps defaults to a separate account/region SQLite path; rejects unverified legacy or mismatched histories; missing billed totals are null.
- No automatic state migration or import. The generated metadata preserves the established bucket naming and legacy key audit. For a custom bucket use reviewed metadata.
- OIDC bootstrap, recovery scripts, GitHub workflow configuration, cross-region support and account-local bootstrap state remain separate work. Never reuse a checkout containing another account's bootstrap state.

## Operator validation (after review/merge)
Use a fresh checkout (preserve existing checkout and history).
```bash
make account-config ACCOUNT=<authorized-account-id>
# Set the exact export printed by the command.
make ops ACTION=services
make audit-cloud
bash scripts/nova-healthcheck.sh
python3 scripts/nova-metrics-diagnostic.py 1
python3 -m unittest discover -s finops/tests -v
make ops-test
bash finops/run.sh collect --days 30
bash finops/run.sh report
```
Cost Explorer activation and cost allocation tags are external prerequisites. No deploy needed for these checks. AWS API queries can incur charges. Old SQLite is retained and not automatically imported.

## Remaining Trello acceptance
INF-16/17: live reviewed plan, state reconciliation and signed-off runtime evidence. INF-18/19: OIDC environment, authorized domain/ACM/HTTPS. INF-26: separate deterministic legacy reconciliation, dry-run only first. INF-20/21/27: sandbox lifecycle/restore tests with approved budget; no active teardown. INF-28/32: branch policy and configuration documentation. INF-33: actual Cost Explorer and budget alert validation. INF-22/23/24/25/29/30/31: production design, risk and cost decisions, isolated acceptance. Proposed INF-37/39/40: live price SKU coverage, persistent collection and least-privilege operator identity. Full account portability and these acceptance tests are not claimed complete.

### Additional safeguards and evidence
`make infra-audit` records state metadata, ownership, inventory, ECS services and runtime health in a private evidence directory. Exit 1 indicates a failed check, exit 2 an incomplete acceptance (Terraform plan and authenticated flows explicitly skipped). Deployment checkout is bound to account/region/bucket/key; existing unverified cached credentials or bootstrap state require a fresh checkout. No files removed. Ops overrides cannot disagree with selected config. Budget verdict is unknown when no forecast exists.

**Superseding status:** see [INFRA-ACCEPTANCE-MATRIX.md](INFRA-ACCEPTANCE-MATRIX.md) for all official infrastructure cards and residual implementation/acceptance blockers. This document records the initial rounds, not a full current release verdict.
