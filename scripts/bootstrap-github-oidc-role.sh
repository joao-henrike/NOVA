#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
STACK_DIR="$ROOT_DIR/bootstrap/github-oidc"
CONFIG_ENV="${NOVA_CONFIG_ENV:-$ROOT_DIR/config/dev.env}"
[[ -f "$CONFIG_ENV" ]] || { echo "Missing account configuration" >&2; exit 2; }
source "$CONFIG_ENV"
[[ "${EXPECTED_AWS_ACCOUNT_ID:-}" =~ ^[0-9]{12}$ && "${AWS_REGION:-}" == us-east-1 ]] || exit 2
[[ "${TF_STATE_BUCKET:-}" == "cloudstart-nova-terraform-state-$EXPECTED_AWS_ACCOUNT_ID" ]] || exit 2
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION" AWS_PAGER=""
DEPLOY_DIR="$ROOT_DIR/.deploy/oidc-$EXPECTED_AWS_ACCOUNT_ID"
TF_DATA_DIR="$DEPLOY_DIR/terraform-data"
ROLE_NAME="cloudstart-nova-github-actions-cd"
CONFIRMATION="${1:-}"

fatal() {
  echo "ERROR: $*" >&2
  exit 1
}

[ "$CONFIRMATION" = "CREATE_GITHUB_OIDC_ROLE" ] || fatal "This creates an AWS IAM OIDC provider and deployment role. Re-run with the exact argument CREATE_GITHUB_OIDC_ROLE after reviewing scripts/bootstrap-github-oidc-role.sh and bootstrap/github-oidc/README.md."

for command_name in aws terraform python3; do
  command -v "$command_name" >/dev/null 2>&1 || fatal "$command_name is required."
done

actual_account="$(aws sts get-caller-identity --query Account --output text)"
[ "$actual_account" = "$EXPECTED_AWS_ACCOUNT_ID" ] || fatal "AWS account mismatch: expected $EXPECTED_AWS_ACCOUNT_ID, got $actual_account."

# Do not silently migrate or detach an existing local state.
for legacy in "$STACK_DIR/terraform.tfstate" "$STACK_DIR/terraform.tfstate.backup"; do
  [[ ! -e "$legacy" ]] || fatal "Legacy OIDC state exists; review and migrate it separately."
done
mkdir -p "$DEPLOY_DIR"
chmod 700 "$DEPLOY_DIR"
export TF_DATA_DIR
export TF_VAR_expected_account_id="$EXPECTED_AWS_ACCOUNT_ID"
export TF_VAR_state_bucket_name="$TF_STATE_BUCKET"
export TF_VAR_aws_region="$AWS_REGION"
export TF_VAR_enable_rebuild_review_role="${TF_VAR_enable_rebuild_review_role:-false}"
[[ "$TF_VAR_enable_rebuild_review_role" == true || "$TF_VAR_enable_rebuild_review_role" == false ]] || fatal "Invalid rebuild review role opt-in"
# Keep each account's state isolated. Do not put it in tracked files.
STATE_FILE="$DEPLOY_DIR/terraform.tfstate"
PLAN_DIR="$(mktemp -d "$DEPLOY_DIR/plan.XXXXXX")"
trap 'rm -rf "$PLAN_DIR"' EXIT
PLAN_FILE="$PLAN_DIR/role.tfplan"
aws s3api get-bucket-location --bucket "$TF_STATE_BUCKET" --expected-bucket-owner "$EXPECTED_AWS_ACCOUNT_ID" --region "$AWS_REGION" >/dev/null

echo "AWS account verified: $actual_account"
echo "Initializing isolated GitHub OIDC bootstrap stack."
terraform -chdir="$STACK_DIR" init -backend=false -input=false -no-color
terraform -chdir="$STACK_DIR" fmt -check -diff
terraform -chdir="$STACK_DIR" validate -no-color

provider_arn="$(aws iam list-open-id-connect-providers --output json | python3 -c '
import json
import sys
items = json.load(sys.stdin).get("OpenIDConnectProviderList", [])
matches = [
    item["Arn"]
    for item in items
    if item.get("Arn", "").endswith(":oidc-provider/token.actions.githubusercontent.com")
]
if len(matches) > 1:
    raise SystemExit("More than one GitHub OIDC provider was returned; refusing to choose automatically.")
print(matches[0] if matches else "")
')"

# Preserve ownership of a provider already managed by this account's state.
# Reuse all other existing providers as read-only data sources.
if [[ -f "$STATE_FILE" ]] && terraform -chdir="$STACK_DIR" state show -state="$STATE_FILE" 'aws_iam_openid_connect_provider.github[0]' >/dev/null 2>&1; then
  unset TF_VAR_existing_github_oidc_provider_arn
elif [ -n "$provider_arn" ]; then
  [[ "$provider_arn" == "arn:aws:iam::$EXPECTED_AWS_ACCOUNT_ID:oidc-provider/token.actions.githubusercontent.com" ]] || fatal "Unexpected provider account"
  export TF_VAR_existing_github_oidc_provider_arn="$provider_arn"
else
  unset TF_VAR_existing_github_oidc_provider_arn
fi

if aws iam get-role --role-name "$ROLE_NAME" >/dev/null 2>&1; then
  if ! terraform -chdir="$STACK_DIR" state show -state="$STATE_FILE" aws_iam_role.github_actions_cd >/dev/null 2>&1; then
    fatal "IAM role $ROLE_NAME already exists but is not in this stack's local state. Review it and import it manually before applying; this script will not adopt or overwrite an unknown role."
  fi
fi

if [[ "$TF_VAR_enable_rebuild_review_role" == true ]] &&
   aws iam get-role --role-name cloudstart-nova-github-actions-rebuild >/dev/null 2>&1; then
  terraform -chdir="$STACK_DIR" state show -state="$STATE_FILE" 'aws_iam_role.github_actions_rebuild_review[0]' >/dev/null 2>&1 ||
    fatal "Existing rebuild role is not owned by this bootstrap state; review manually."
fi

rm -f "$PLAN_FILE"
terraform -chdir="$STACK_DIR" plan \
  -input=false \
  -no-color \
  -state="$STATE_FILE" \
  -out="$PLAN_FILE"

echo
echo "The plan reuses an existing GitHub OIDC provider unchanged, or creates it only when missing."
echo "It creates/updates only the NOVA development deployment role and never deletes a shared OIDC provider."
echo "No root application infrastructure, databases, or ECS services are changed by this bootstrap."
terraform -chdir="$STACK_DIR" show -json "$PLAN_FILE" > "$PLAN_DIR/plan.json"
python3 - "$PLAN_DIR/plan.json" <<'PY'
import json
import sys
with open(sys.argv[1]) as f:
    plan = json.load(f)
for resource in plan.get("resource_changes", []):
    if resource.get("mode") == "managed" and "delete" in resource["change"]["actions"]:
        raise SystemExit("Refusing deletion or replacement: " + resource["address"])
PY
read -r -p "Type APPLY_OIDC $EXPECTED_AWS_ACCOUNT_ID to apply the reviewed plan: " answer
[[ "$answer" == "APPLY_OIDC $EXPECTED_AWS_ACCOUNT_ID" ]] || fatal "Plan not approved"
terraform -chdir="$STACK_DIR" apply -input=false "$PLAN_FILE"

role_arn="$(terraform -chdir="$STACK_DIR" output -state="$STATE_FILE" -raw github_actions_cd_role_arn)"
case "$role_arn" in
  "arn:aws:iam::$EXPECTED_AWS_ACCOUNT_ID:role/$ROLE_NAME") ;;
  *) fatal "Terraform returned an unexpected deployment role ARN: $role_arn" ;;
esac

echo
echo "GitHub Actions deployment role created:"
echo "$role_arn"
echo
echo "Configure the development GitHub Environment variables explicitly after verifying the role:"
printf 'EXPECTED_AWS_ACCOUNT_ID=%s\nTF_STATE_BUCKET=%s\nAWS_CD_ROLE_ARN=%s\n' "$EXPECTED_AWS_ACCOUNT_ID" "$TF_STATE_BUCKET" "$role_arn"
if [[ "$TF_VAR_enable_rebuild_review_role" == true ]]; then
  review_arn="$(terraform -chdir="$STACK_DIR" output -state="$STATE_FILE" -raw github_actions_rebuild_review_role_arn)"
  [[ "$review_arn" == "arn:aws:iam::$EXPECTED_AWS_ACCOUNT_ID:role/cloudstart-nova-github-actions-rebuild" ]] || fatal "Unexpected rebuild review role ARN"
  printf 'AWS_REBUILD_ROLE_ARN=%s\n' "$review_arn"
fi
echo "No GitHub variables were changed. Preserve the private OIDC Terraform state at $STATE_FILE."
