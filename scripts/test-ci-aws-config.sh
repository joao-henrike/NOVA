#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export EXPECTED_AWS_ACCOUNT_ID=123456789012 AWS_REGION=us-east-1
export TF_STATE_BUCKET=cloudstart-nova-terraform-state-123456789012 NOVA_CI_MODE=cd
export NOVA_CI_ROLE_ARN=arn:aws:iam::123456789012:role/cloudstart-nova-github-actions-cd
bash scripts/validate-ci-aws-config.sh
reject() {
  if env "$@" bash scripts/validate-ci-aws-config.sh; then
    echo "Unexpected acceptance: $*" >&2
    exit 1
  fi
}
reject EXPECTED_AWS_ACCOUNT_ID=
reject AWS_REGION=us-west-2
reject TF_STATE_BUCKET=wrong-bucket
reject NOVA_CI_ROLE_ARN=arn:aws:iam::999999999999:role/cloudstart-nova-github-actions-cd
reject NOVA_CI_MODE=rebuild
reject NOVA_CI_ROLE_ARN=
NOVA_CI_MODE=rebuild NOVA_CI_ROLE_ARN=arn:aws:iam::123456789012:role/cloudstart-nova-github-actions-rebuild bash scripts/validate-ci-aws-config.sh
echo "AWS CI scope tests passed"
