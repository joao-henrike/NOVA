#!/usr/bin/env bash
# INF-16/17 evidence collection. No Terraform apply, secret reads, or resource updates.
set -Eeuo pipefail
umask 077
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
export NOVA_CONFIG_ENV="${NOVA_CONFIG_ENV:-$ROOT_DIR/config/dev.env}"
set -a
source "$NOVA_CONFIG_ENV"
set +a
export AWS_PAGER="" AWS_DEFAULT_REGION="$AWS_REGION"
[[ "$EXPECTED_AWS_ACCOUNT_ID" =~ ^[0-9]{12}$ && "$AWS_REGION" == us-east-1 ]] || exit 2
actual="$(aws sts get-caller-identity --region "$AWS_REGION" --query Account --output text)"
[[ "$actual" == "$EXPECTED_AWS_ACCOUNT_ID" ]] || { echo "Wrong AWS account" >&2; exit 2; }
mkdir -p "$ROOT_DIR/.deploy"
dir="$(mktemp -d "$ROOT_DIR/.deploy/infra-acceptance.XXXXXX")"
results="$dir/results.tsv"
printf 'check\tresult\texit_code\n' > "$results"
run() {
  local label="$1" rc=0; shift
  "$@" > "$dir/$label.log" 2>&1 || rc=$?
  if [[ "$rc" == 0 ]]; then
    printf '%s\tPASS\t0\n' "$label" >> "$results"
  else
    printf '%s\tFAIL\t%s\n' "$label" "$rc" >> "$results"
  fi
}
printf 'Account=%s Region=%s Commit=%s UTC=%s\n' "$actual" "$AWS_REGION" "$(git rev-parse HEAD)" "$(date -u +%FT%TZ)" > "$dir/scope.txt"
run state_metadata aws s3api head-object --bucket "$TF_STATE_BUCKET" --key "$TF_STATE_KEY" --expected-bucket-owner "$actual" --region "$AWS_REGION" --query '{Size:ContentLength,LastModified:LastModified,Encryption:ServerSideEncryption}'
run ownership python3 scripts/check-cloud-state-ownership.py
run services bash scripts/nova-ops.sh services
# The healthcheck, not merely a successful inventory API call, validates runtime health.
run inventory bash scripts/destroy-all.sh --inventory-only
run healthcheck bash scripts/nova-healthcheck.sh
if grep -Eq 'WARN: [1-9][0-9]*|^\[WARN' "$dir/healthcheck.log" && grep -q $'^healthcheck\tPASS\t' "$results"; then
  sed -i $'s/^healthcheck\tPASS\t0$/healthcheck\tWARN\t0/' "$results"
fi
printf 'terraform_plan_review\tSKIP\t-\nfunctional_authenticated\tSKIP\t-\n' >> "$results"
cat "$results"
printf 'Evidence directory: %s\n' "$dir"
if grep -q $'\tFAIL\t' "$results"; then exit 1; fi
# Missing plan review/functional acceptance must never be reported as full PASS.
exit 2
