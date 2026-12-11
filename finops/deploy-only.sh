#!/usr/bin/env bash
# Update only FinOps/monitoring; never build images or provision secrets.
set -Eeuo pipefail
set +x
umask 077
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
ACCOUNT="${1:?Usage: bash finops/deploy-only.sh EXPECTED_ACCOUNT_ID}"
[[ "$ACCOUNT" =~ ^[0-9]{12}$ ]] || exit 2
[[ "$(git branch --show-current)" == main && -z "$(git status --porcelain)" ]] || { echo "Clean main required" >&2; exit 1; }
git pull --ff-only origin main
export NOVA_CONFIG_ENV="$ROOT/.deploy/account-$ACCOUNT.env"
set -a
source "$NOVA_CONFIG_ENV"
set +a
export PATH="$ROOT/.tools/bin:$PATH" AWS_DEFAULT_REGION=us-east-1 AWS_PAGER=""
[[ "$EXPECTED_AWS_ACCOUNT_ID" == "$ACCOUNT" && "$AWS_REGION" == us-east-1 &&
   "$TF_STATE_BUCKET" == "cloudstart-nova-terraform-state-$ACCOUNT" &&
   "$TF_STATE_KEY" == cloudstart/dev/terraform.tfstate ]] || exit 1
[[ "$(aws sts get-caller-identity --query Account --output text)" == "$ACCOUNT" ]] || exit 1
bash scripts/bind-deployment-scope.sh
exec 9>.deploy/infrastructure-ops.lock
flock -n 9
SECRET_JSON="$(aws secretsmanager get-secret-value --secret-id cloudstart-dev/monitoring/grafana-admin --query SecretString --output text)"
export TF_VAR_grafana_admin_password="$(jq -er '.password | select(type=="string" and length>=12)' <<< "$SECRET_JSON")"
export TF_VAR_zabbix_initial_api_password="$(jq -er '.zabbix_password | select(type=="string" and length>=32)' <<< "$SECRET_JSON")"
export TF_VAR_zabbix_api_password_mode=steady
unset SECRET_JSON
source .deploy/db-secret-arns.env
source .deploy/backend-auth-secret-arn.env
export TF_VAR_db_runtime_secret_arn="${DB_RUNTIME_SECRET_ARN:?}"
export TF_VAR_db_migrator_secret_arn="${DB_MIGRATOR_SECRET_ARN:?}"
export TF_VAR_backend_auth_secret_arn="${BACKEND_AUTH_SECRET_ARN:?}"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT
export TF_DATA_DIR="$WORK/terraform-data"
terraform init -backend-config="bucket=$TF_STATE_BUCKET" -backend-config="region=$AWS_REGION" -backend-config="key=$TF_STATE_KEY" -reconfigure -input=false
[[ "$(terraform output -raw aws_account_id)" == "$ACCOUNT" ]] || exit 1
python3 scripts/check-cloud-state-ownership.py
cluster="$(terraform output -raw ecs_cluster_name)"
[[ "$cluster" == cloudstart-dev-cluster ]] || exit 1
service_snapshot() {
  aws ecs describe-services --cluster "$cluster" --services cloudstart-dev-frontend cloudstart-dev-backend --output json |
    jq -ce 'if (.failures|length)==0 and (.services|length)==2 and all(.services[]; .status=="ACTIVE" and .desiredCount>0 and .runningCount==.desiredCount and .pendingCount==0 and (.deployments|length)==1 and .deployments[0].rolloutState=="COMPLETED") then [.services[]|{serviceName,taskDefinition,desiredCount}]|sort_by(.serviceName) else error("Application not stable") end'
}
before="$(service_snapshot)"
image_tag() {
  local component="$1" arn image repo
  arn="$(jq -er --arg n "cloudstart-dev-$component" '.[]|select(.serviceName==$n)|.taskDefinition' <<< "$before")"
  repo="$(terraform output -raw "${component}_ecr_repository_url")"
  image="$(aws ecs describe-task-definition --task-definition "$arn" --query "taskDefinition.containerDefinitions[?name=='$component'].image | [0]" --output text)"
  [[ "$repo" == "$ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/"* && "$image" == "$repo:"* ]] || exit 1
  tag="${image#"$repo:"}"
  [[ "$tag" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$ ]] || exit 1
  printf '%s\n' "$tag"
}
front="$(image_tag frontend)"
back="$(image_tag backend)"
make test-deployment-contracts
terraform plan -refresh=true -lock=true -input=false -var-file=config/dev.tfvars \
  -var='deploy_application=true' -var='start_application_services=true' \
  -var="frontend_image_tag=$front" -var="backend_image_tag=$back" \
  -out="$WORK/finops.tfplan"
terraform show -json "$WORK/finops.tfplan" > "$WORK/finops.json"
jq -r '.resource_changes[] | select(.mode=="managed" and .change.actions!=["no-op"]) | [.address, (.change.actions|join(","))]|@tsv' "$WORK/finops.json"
jq -e '
  (.errored != true) and (.complete != false) and ((.deferred_changes // [])|length==0) and
  all(.resource_changes[] | select(.mode=="managed" and .change.actions!=["no-op"]);
    if .address=="aws_ecs_task_definition.monitoring" then
      (.change.actions==["delete","create"] or .change.actions==["create","delete"])
    elif .address=="aws_ecs_service.monitoring" then
      .change.actions==["update"] and
      ((.change.before|del(.task_definition)) == (.change.after|del(.task_definition)))
    elif .address=="aws_iam_role_policy.ecs_finops_readonly" then .change.actions==["update"]
    elif .address=="aws_s3_object.finops_worker" or .address=="aws_s3_object.finops_renderer" then
      (.change.actions==["create"] or .change.actions==["update"])
    else false end)' "$WORK/finops.json" >/dev/null || { echo "BLOCKED: changes outside FinOps scope" >&2; exit 1; }
bash scripts/check-application-plan.sh "$WORK/finops.json"
python3 scripts/check-monitoring-task-size.py "$WORK/finops.json"
python3 scripts/release_plan_gate.py application "$WORK/finops.tfplan" "$WORK/finops.json"
terraform apply -input=false "$WORK/finops.tfplan"
python3 scripts/wait-ecs-stable.py "$AWS_REGION" "$cluster" cloudstart-dev-monitoring
bash scripts/verify-monitoring-deploy.sh
after="$(service_snapshot)"
[[ "$(jq -c 'map(del(.desiredCount))' <<< "$before")" == "$(jq -c 'map(del(.desiredCount))' <<< "$after")" ]] || { echo "Application revision changed; investigate" >&2; exit 1; }
# Scaling is permitted independently of this deploy; report it, do not reset counts.
if [[ "$before" != "$after" ]]; then echo "Application capacity changed independently; revisions preserved."; fi
task="$(aws ecs list-tasks --cluster "$cluster" --service-name cloudstart-dev-monitoring --desired-status RUNNING --query 'taskArns[0]' --output text)"
[[ "$task" == arn:aws:ecs:"$AWS_REGION":"$ACCOUNT":task/* ]] || exit 1
aws logs filter-log-events --log-group-name /ecs/cloudstart-dev/finops \
  --log-stream-names "finops-collector/finops-collector/${task##*/}" \
  --start-time "$(( ($(date +%s) - 1800) * 1000 ))" \
  --filter-pattern '"nova_finops_live_report"' --output json |
  jq -e '.events|any(.[]; try (.message|fromjson|.event=="nova_finops_live_report" and .status=="ok") catch false)' >/dev/null
echo "FinOps deployment and publication verified. Generate a private URL:"
echo "bash finops/live-url.sh $ACCOUNT"
