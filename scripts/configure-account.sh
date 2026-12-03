#!/usr/bin/env bash
# Generate non-secret local metadata; never change AWS resources or tracked files.
set -Eeuo pipefail
umask 077
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
expected="${1:-}"
[[ "$#" -eq 1 && "$expected" =~ ^[0-9]{12}$ ]] || { echo "Usage: make account-config ACCOUNT=<12-digit-account-id>" >&2; exit 2; }
region=us-east-1
actual="$(aws sts get-caller-identity --region "$region" --query Account --output text --no-cli-pager)"
[[ "$actual" == "$expected" ]] || { echo "AWS account mismatch; refusing to generate metadata" >&2; exit 2; }
dir="$ROOT_DIR/.deploy"
mkdir -p "$dir"
chmod 700 "$dir"
dest="$dir/account-$expected.env"
tmp="$(mktemp "$dir/account.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
printf '%s\n' "AWS_REGION=$region" "EXPECTED_AWS_ACCOUNT_ID=$expected" \
  "TF_STATE_BUCKET=cloudstart-nova-terraform-state-$expected" \
  "TF_STATE_KEY=cloudstart/dev/terraform.tfstate" \
  "LEGACY_TF_STATE_KEYS=cloudstart/redeploy-2026-10-08/terraform.tfstate,cloudstart/terraform.tfstate" > "$tmp"
if [[ -e "$dest" || -L "$dest" ]]; then
  [[ ! -L "$dest" && -f "$dest" ]] && cmp -s "$tmp" "$dest" || { echo "Existing metadata differs; review manually" >&2; exit 2; }
else
  # No overwrite even if a second invocation races this one.
  ln "$tmp" "$dest"
fi
printf 'Metadata ready. Export in this shell:\nexport NOVA_CONFIG_ENV=%q\n' "$dest"
