#!/usr/bin/env bash
# Local-only guard; must run after the caller has verified STS.
set -Eeuo pipefail
umask 077
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${EXPECTED_AWS_ACCOUNT_ID:?Missing account}" "${AWS_REGION:?Missing region}" "${TF_STATE_BUCKET:?Missing bucket}" "${TF_STATE_KEY:?Missing key}"
[[ "$EXPECTED_AWS_ACCOUNT_ID" =~ ^[0-9]{12}$ && "$AWS_REGION" == us-east-1 ]] || exit 2
[[ "$(aws sts get-caller-identity --region "$AWS_REGION" --query Account --output text --no-cli-pager)" == "$EXPECTED_AWS_ACCOUNT_ID" ]] || { echo "Wrong AWS account" >&2; exit 2; }
dir="$ROOT_DIR/.deploy"
mkdir -p "$dir"
chmod 700 "$dir"
marker="$dir/deployment-scope"
tmp="$(mktemp "$dir/scope.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
printf '%s\n' "$EXPECTED_AWS_ACCOUNT_ID" "$AWS_REGION" "$TF_STATE_BUCKET" "$TF_STATE_KEY" > "$tmp"
if [[ -e "$marker" || -L "$marker" ]]; then
  [[ ! -L "$marker" && -f "$marker" ]] && cmp -s "$tmp" "$marker" || { echo "Checkout bound to another deployment scope; use a fresh checkout." >&2; exit 2; }
  exit 0
fi
for path in "$dir/grafana-admin-password" "$dir/db-secret-arns.env" "$dir/backend-auth-secret-arn.env" "$ROOT_DIR/bootstrap/terraform.tfstate" "$ROOT_DIR/bootstrap/terraform.tfstate.backup"; do
  if [[ -e "$path" || -L "$path" ]]; then
    echo "Unverified cached deployment material exists; use a fresh checkout. No files removed." >&2
    exit 2
  fi
done
ln "$tmp" "$marker"
echo "Local deployment scope bound."
