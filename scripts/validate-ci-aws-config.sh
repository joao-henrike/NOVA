#!/usr/bin/env bash
# Validate explicit scope before requesting a GitHub OIDC token.
set -euo pipefail
fail() { echo "AWS CI configuration rejected: $*" >&2; exit 2; }
[[ "${EXPECTED_AWS_ACCOUNT_ID:-}" =~ ^[0-9]{12}$ ]] || fail "expected account is missing or invalid"
[[ "${AWS_REGION:-}" == us-east-1 ]] || fail "unsupported region"
[[ "${TF_STATE_BUCKET:-}" == "cloudstart-nova-terraform-state-$EXPECTED_AWS_ACCOUNT_ID" ]] || fail "state bucket does not match selected account"
case "${NOVA_CI_MODE:-}" in
  cd) role=cloudstart-nova-github-actions-cd ;;
  rebuild) role=cloudstart-nova-github-actions-rebuild ;;
  *) fail "unknown execution mode" ;;
esac
[[ "${NOVA_CI_ROLE_ARN:-}" == "arn:aws:iam::$EXPECTED_AWS_ACCOUNT_ID:role/$role" ]] || fail "role ARN is missing, cross-account or incompatible with mode"
case "${1:-}" in
  "") ;;
  --verify-identity)
    actual="$(aws sts get-caller-identity --region "$AWS_REGION" --query Account --output text)"
    [[ "$actual" == "$EXPECTED_AWS_ACCOUNT_ID" ]] || fail "STS account mismatch"
    ;;
  *) fail "invalid option" ;;
esac
echo "AWS CI scope verified: $NOVA_CI_MODE / $EXPECTED_AWS_ACCOUNT_ID / $AWS_REGION"
