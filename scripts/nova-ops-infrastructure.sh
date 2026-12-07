#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
CONFIG_ENV="${NOVA_CONFIG_ENV:-$ROOT_DIR/config/dev.env}"
export NOVA_CONFIG_ENV="$CONFIG_ENV"
TFVARS_FILE="$ROOT_DIR/config/dev.tfvars"
SECRET_DIR="$ROOT_DIR/.deploy"
TOOLS_BIN="$ROOT_DIR/.tools/bin"
OPS_DATA_DIR="$SECRET_DIR/terraform-ops-data"
PLUGIN_CACHE_DIR="$SECRET_DIR/terraform-provider-cache"
TF_CLI_CONFIG_FILE="$SECRET_DIR/terraform-ops.tfrc"

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '\n==> %s\n' "$*"; }
require_command() { command -v "$1" >/dev/null 2>&1 || fail "Required command unavailable: $1"; }

read_tfvar() {
  local key="$1" fallback="$2" value=""
  value="$(awk -v k="$key" '$1 == k && $2 == "=" { $1=""; $2=""; sub(/^[[:space:]]+/, ""); sub(/[[:space:]]+#.*/, ""); gsub(/^"|"$/, ""); print; exit }' "$TFVARS_FILE")"
  printf '%s' "${value:-$fallback}"
}

[[ -f "$CONFIG_ENV" && -f "$TFVARS_FILE" ]] || fail "Missing committed development configuration."
set -a
# shellcheck disable=SC1090
source "$CONFIG_ENV"
set +a
: "${AWS_REGION:?AWS_REGION is required}"
: "${EXPECTED_AWS_ACCOUNT_ID:?EXPECTED_AWS_ACCOUNT_ID is required}"
: "${TF_STATE_BUCKET:?TF_STATE_BUCKET is required}"
: "${TF_STATE_KEY:?TF_STATE_KEY is required}"

export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
export PATH="$TOOLS_BIN:$PATH"
export TF_DATA_DIR="$OPS_DATA_DIR" TF_PLUGIN_CACHE_DIR="$PLUGIN_CACHE_DIR" TF_CLI_CONFIG_FILE
PROJECT_NAME="$(read_tfvar project_name cloudstart)"
ENVIRONMENT="$(read_tfvar environment dev)"
CLUSTER="${PROJECT_NAME}-${ENVIRONMENT}-cluster"
APP_DB="${PROJECT_NAME}-${ENVIRONMENT}-db"
MONITORING_DB="${PROJECT_NAME}-${ENVIRONMENT}-monitoring-db"
FRONTEND_DESIRED="$(read_tfvar frontend_desired_task_count 2)"
BACKEND_DESIRED="$(read_tfvar backend_desired_task_count 2)"
FRONTEND_MIN="$(read_tfvar frontend_min_task_count 2)"
BACKEND_MIN="$(read_tfvar backend_min_task_count 2)"
FRONTEND_MAX="$(read_tfvar frontend_max_task_count 6)"
BACKEND_MAX="$(read_tfvar backend_max_task_count 6)"
MONITORING_DESIRED="$(read_tfvar monitoring_desired_count 1)"

require_command aws
require_command jq
require_command terraform
require_command git
require_command python3
require_command flock
[[ -z "$(git status --porcelain)" ]] || fail "Clean checkout required."
if [[ "${2:-}" != --preview ]]; then
  [[ "$(git branch --show-current)" == "main" || "$(git branch --show-current)" == "TESTE1" ]] || fail "Full infrastructure mutations are only allowed from main or TESTE1."
fi
[[ "$PROJECT_NAME" == cloudstart && "$ENVIRONMENT" == dev && "$AWS_REGION" == us-east-1 && "$TF_STATE_BUCKET" == "cloudstart-nova-terraform-state-$EXPECTED_AWS_ACCOUNT_ID" && "$TF_STATE_KEY" == cloudstart/dev/terraform.tfstate ]] || fail "Unexpected lifecycle scope."
actual_account="$(aws sts get-caller-identity --query Account --output text --region "$AWS_REGION")"
[[ "$actual_account" == "$EXPECTED_AWS_ACCOUNT_ID" ]] || fail "AWS account mismatch: expected $EXPECTED_AWS_ACCOUNT_ID, got $actual_account."

bash "$ROOT_DIR/scripts/bind-deployment-scope.sh"
mkdir -p "$SECRET_DIR" "$OPS_DATA_DIR" "$PLUGIN_CACHE_DIR"
chmod 700 "$SECRET_DIR" "$OPS_DATA_DIR" "$PLUGIN_CACHE_DIR"
printf 'plugin_cache_dir = "%s"\n' "$PLUGIN_CACHE_DIR" > "$TF_CLI_CONFIG_FILE"
chmod 600 "$TF_CLI_CONFIG_FILE"
# Local exclusion only; other operators and CI must be frozen separately.
exec 9>"$SECRET_DIR/infrastructure-ops.lock"
flock -n 9 || fail "Another local infrastructure operation is running."
JOURNAL="$SECRET_DIR/infrastructure-ops-$EXPECTED_AWS_ACCOUNT_ID.log"
phase() { printf "%s\t%s\t%s\n" "$(date -u +%FT%TZ)" "$1" "$2" >> "$JOURNAL"; }
trap 'rc=$?; if (( rc != 0 && rc != 2 )); then phase "${MODE:-unknown}" "FAILED_EXIT_$rc"; fi' EXIT

load_runtime_variables() {
  local grafana_file="$SECRET_DIR/grafana-admin-password"
  local db_file="$SECRET_DIR/db-secret-arns.env"
  local auth_file="$SECRET_DIR/backend-auth-secret-arn.env"
  [[ -s "$grafana_file" && -s "$db_file" && -s "$auth_file" ]] || fail "Missing local .deploy secrets/ARN metadata. Reuse the deployment workspace; refusing to rotate credentials or guess ARNs."
  # shellcheck disable=SC1090
  source "$db_file"
  # shellcheck disable=SC1090
  source "$auth_file"
  [[ -n "${DB_RUNTIME_SECRET_ARN:-}" && -n "${DB_MIGRATOR_SECRET_ARN:-}" && -n "${BACKEND_AUTH_SECRET_ARN:-}" ]] || fail "Required secret ARN metadata is incomplete."
  export TF_VAR_grafana_admin_password
  TF_VAR_grafana_admin_password="$(cat "$grafana_file")"
  export TF_VAR_db_runtime_secret_arn="$DB_RUNTIME_SECRET_ARN"
  export TF_VAR_db_migrator_secret_arn="$DB_MIGRATOR_SECRET_ARN"
  export TF_VAR_backend_auth_secret_arn="$BACKEND_AUTH_SECRET_ARN"
  export TF_VAR_deploy_application=true TF_VAR_start_application_services=false

  local component service td image container tag repo digest
  for component in frontend backend; do
    service="${PROJECT_NAME}-${ENVIRONMENT}-${component}"
    td="$(aws ecs describe-services --cluster "$CLUSTER" --services "$service" --query 'services[0].taskDefinition' --output text --region "$AWS_REGION")"
    [[ -n "$td" && "$td" != "None" ]] || fail "Could not find active ECS task definition for $service."
    container="$(read_tfvar "${component}_container_name" "$component")"
    image="$(aws ecs describe-task-definition --task-definition "$td" --query "taskDefinition.containerDefinitions[?name=='$container'].image | [0]" --output text --region "$AWS_REGION")"
    repo="$EXPECTED_AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/$PROJECT_NAME-$ENVIRONMENT-$component"
    if [[ "$image" == "$repo@"* ]]; then
      digest="${image#*@}"
      [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || fail "Invalid deployed image digest"
      tag="$(read_tfvar "${component}_image_tag" invalid)"
    elif [[ "$image" == "$repo:"* ]]; then
      tag="${image##*:}"; digest=""
      [[ "$tag" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$ ]] || fail "Invalid deployed image tag"
    else
      fail "Unexpected deployed repository for $service"
    fi
    export "TF_VAR_${component}_image_tag=$tag" "TF_VAR_${component}_image_digest=$digest"
  done
}

initialize_terraform() {
  log "Verifying protected Terraform state bucket"
  bash "$ROOT_DIR/scripts/ensure-terraform-state.sh" --verify-only
  log "Initializing remote Terraform state"
  terraform init -backend-config="bucket=$TF_STATE_BUCKET" -backend-config="region=$AWS_REGION" -backend-config="key=$TF_STATE_KEY" -reconfigure -input=false -no-color
}

plan_scope_is_safe() {
  python3 "$ROOT_DIR/scripts/ops_plan_guard.py" "$1" "$2" || fail "Terraform plan exceeded the NOVA Ops contract. No apply performed."
}

create_and_review_plan() {
  local mode="$1" nat alb plan_file plan_json
  local -a targets=()
  case "$mode" in
    shutdown) nat=false; alb=false ;;
    resume-network)
      nat=true; alb=true
      # Only the fixed network dependency closure. No caller-controlled targets.
      targets=(
        -target=aws_eip.nat -target=aws_nat_gateway.this -target=aws_route_table.private_app
        -target=aws_lb.this -target=aws_lb_target_group.frontend -target=aws_lb_target_group.backend
        -target=aws_lb_target_group.grafana -target=aws_lb_listener.http -target=aws_lb_listener.https
        -target=aws_lb_listener_rule.backend -target=aws_lb_listener_rule.grafana
        -target=aws_vpc_security_group_ingress_rule.alb_http -target=aws_vpc_security_group_ingress_rule.alb_https
        -target=aws_vpc_security_group_egress_rule.alb_to_frontend -target=aws_vpc_security_group_egress_rule.alb_to_backend
        -target=aws_vpc_security_group_egress_rule.alb_to_grafana -target=aws_vpc_security_group_ingress_rule.frontend_from_alb
        -target=aws_vpc_security_group_ingress_rule.backend_from_alb -target=aws_vpc_security_group_ingress_rule.monitoring_from_alb
      )
      ;;
    resume-services) nat=true; alb=true ;;
    *) fail "Unknown infrastructure mode: $mode" ;;
  esac
  plan_file="$SECRET_DIR/terraform-ops-$mode.tfplan"
  plan_json="$SECRET_DIR/terraform-ops-$mode.json"
  rm -f "$plan_file" "$plan_json"
  log "Creating $mode plan (NAT=$nat, ALB=$alb)"
  terraform plan -refresh=true -lock=true -input=false -no-color \
    -var-file="$TFVARS_FILE" \
    -var='deploy_application=true' \
    -var='start_application_services=false' \
    -var="enable_nat_gateways=$nat" \
    -var="enable_public_alb=$alb" \
    -var="frontend_image_tag=$TF_VAR_frontend_image_tag" \
    -var="backend_image_tag=$TF_VAR_backend_image_tag" \
    -var="frontend_image_digest=$TF_VAR_frontend_image_digest" \
    -var="backend_image_digest=$TF_VAR_backend_image_digest" \
    "${targets[@]}" \
    -out="$plan_file"
  chmod 600 "$plan_file"
  terraform show -json "$plan_file" > "$plan_json"
  chmod 600 "$plan_json"
  plan_scope_is_safe "$mode" "$plan_json"
  sha256sum "$plan_file" > "$plan_file.sha256"
  printf '\nChanges in the guarded Terraform plan:\n'
  jq -r '.resource_changes[]? | select(.change.actions != ["no-op"]) | "  \(.address) => \(.change.actions | join(","))"' "$plan_json"
  # Do not print raw plan contents, which can contain sensitive values.
  printf "Private saved plan: %s\n" "$plan_file"
}

confirm_exact() {
  local expected="$1" typed
  [[ -t 0 ]] || fail "Interactive confirmation required; type: $expected"
  printf '\nType exactly [%s]: ' "$expected"
  read -r typed
  [[ "$typed" == "$expected" ]] || fail "Confirmation mismatch. No infrastructure apply performed."
}


service_desired_count() {
  aws ecs describe-services --cluster "$CLUSTER" --services "$1" --query 'services[0].desiredCount' --output text --region "$AWS_REGION"
}
service_running_count() {
  aws ecs describe-services --cluster "$CLUSTER" --services "$1" --query 'services[0].runningCount' --output text --region "$AWS_REGION"
}
stop_application_service() {
  local component="$1" service maximum resource_id suspended
  service="${PROJECT_NAME}-${ENVIRONMENT}-${component}"
  resource_id="service/$CLUSTER/$service"
  case "$component" in frontend|backend) ;; *) fail "Unsupported application ECS service" ;; esac
  maximum="$(aws application-autoscaling describe-scalable-targets --service-namespace ecs --resource-ids "$resource_id" --scalable-dimension ecs:service:DesiredCount --query 'ScalableTargets[0].MaxCapacity' --output text --region "$AWS_REGION")"
  [[ "$maximum" =~ ^[0-9]+$ ]] || fail "Missing actual autoscaling maximum"
  suspended='{"DynamicScalingInSuspended":true,"DynamicScalingOutSuspended":true,"ScheduledScalingSuspended":true}'
  aws application-autoscaling register-scalable-target --service-namespace ecs --resource-id "$resource_id" --scalable-dimension ecs:service:DesiredCount --min-capacity 0 --max-capacity "$maximum" --suspended-state "$suspended" --region "$AWS_REGION" >/dev/null
  aws ecs update-service --cluster "$CLUSTER" --service "$service" --desired-count 0 --region "$AWS_REGION" >/dev/null
  log "Requested $service desiredCount=0; scaling is suspended."
}
stop_all_workloads() {
  local frontend="${PROJECT_NAME}-${ENVIRONMENT}-frontend"
  local backend="${PROJECT_NAME}-${ENVIRONMENT}-backend"
  local monitoring="${PROJECT_NAME}-${ENVIRONMENT}-monitoring"
  stop_application_service backend
  stop_application_service frontend
  aws ecs update-service --cluster "$CLUSTER" --service "$monitoring" --desired-count 0 --region "$AWS_REGION" >/dev/null
  log "Waiting for all ECS services to become stable at zero tasks"
  aws ecs wait services-stable --cluster "$CLUSTER" --services "$frontend" "$backend" "$monitoring" --region "$AWS_REGION"
  local service desired running
  for service in "$frontend" "$backend" "$monitoring"; do
    desired="$(service_desired_count "$service")"
    running="$(service_running_count "$service")"
    local pending
    pending="$(aws ecs describe-services --cluster "$CLUSTER" --services "$service" --query 'services[0].pendingCount' --output text --region "$AWS_REGION")"
    [[ "$desired" == 0 && "$running" == 0 && "$pending" == 0 ]] || fail "$service has desired=$desired and running=$running. Refusing RDS/network shutdown."
  done
}
database_state() {
  aws rds describe-db-instances --db-instance-identifier "$1" --query 'DBInstances[0].DBInstanceStatus' --output text --region "$AWS_REGION"
}
stop_database_for_shutdown() {
  local identifier="$1" state
  state="$(database_state "$identifier")"
  case "$state" in
    available) log "Stopping RDS instance $identifier"; aws rds stop-db-instance --db-instance-identifier "$identifier" --region "$AWS_REGION" >/dev/null ;;
    stopped) log "RDS instance $identifier is already stopped." ;;
    stopping) log "RDS instance $identifier is already stopping." ;;
    *) fail "RDS instance $identifier is in state '$state'. Expected available or stopped." ;;
  esac
}
wait_for_database_stopped() {
  local identifier="$1" state
  state="$(database_state "$identifier")"
  [[ "$state" == stopped ]] && return
  log "Waiting for RDS instance $identifier to stop"
  # AWS CLI has no portable db-instance-stopped waiter; poll a bounded interval.
  for _ in $(seq 1 120); do
    state="$(database_state "$identifier")"
    case "$state" in
      stopped) return 0 ;;
      stopping) sleep 15 ;;
      *) fail "Unexpected RDS state while stopping: $identifier ($state)" ;;
    esac
  done
  fail "Timed out waiting for RDS stop: $identifier"
}
start_database_for_resume() {
  local identifier="$1" state
  state="$(database_state "$identifier")"
  case "$state" in
    available) log "RDS instance $identifier is already available." ;;
    stopped) log "Starting RDS instance $identifier"; aws rds start-db-instance --db-instance-identifier "$identifier" --region "$AWS_REGION" >/dev/null ;;
    starting) log "RDS instance $identifier is already starting." ;;
    *) fail "RDS instance $identifier is in state '$state'. Resolve transition before starting workloads." ;;
  esac
}
wait_for_database_available() {
  log "Waiting for RDS instance $1 to become available"
  aws rds wait db-instance-available --db-instance-identifier "$1" --region "$AWS_REGION"
}
start_all_workloads() {
  python3 "$ROOT_DIR/scripts/ops_capacity.py" restore --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json" --confirm "RESUME cloudstart-dev $EXPECTED_AWS_ACCOUNT_ID"
  aws ecs wait services-stable --cluster "$CLUSTER" --services "${PROJECT_NAME}-${ENVIRONMENT}-frontend" "${PROJECT_NAME}-${ENVIRONMENT}-backend" "${PROJECT_NAME}-${ENVIRONMENT}-monitoring" --region "$AWS_REGION"
  python3 "$ROOT_DIR/scripts/ops_capacity.py" check --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json"
}

shutdown() {
  load_runtime_variables
  initialize_terraform
  create_and_review_plan shutdown
  if [[ "${PREVIEW_ONLY:-false}" == true ]]; then phase shutdown PREVIEW; return; fi
  confirm_exact "SHUTDOWN ${PROJECT_NAME}-${ENVIRONMENT} $EXPECTED_AWS_ACCOUNT_ID"
  phase shutdown APPROVED
  python3 "$ROOT_DIR/scripts/ops_capacity.py" capture --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json"
  stop_all_workloads
  phase shutdown WORKLOADS_STOPPED
  stop_database_for_shutdown "$APP_DB"
  stop_database_for_shutdown "$MONITORING_DB"
  wait_for_database_stopped "$APP_DB"
  wait_for_database_stopped "$MONITORING_DB"
  phase shutdown DATABASES_STOPPED
  create_and_review_plan shutdown
  python3 "$ROOT_DIR/scripts/release_plan_gate.py" shutdown "$SECRET_DIR/terraform-ops-shutdown.tfplan" "$SECRET_DIR/terraform-ops-shutdown.json"
  log "Applying the reviewed infrastructure shutdown plan"
  sha256sum -c "$SECRET_DIR/terraform-ops-shutdown.tfplan.sha256"
  terraform apply -input=false -auto-approve "$SECRET_DIR/terraform-ops-shutdown.tfplan"
  phase shutdown NETWORK_APPLIED
  phase shutdown COMPLETE
  log "NOVA infrastructure shutdown completed"
  printf '\nRemoved: ECS running tasks, public ALB/listeners/target groups, per-AZ NAT Gateways and their public IPv4 allocations.\n'
  printf 'Preserved: VPC/subnets/route tables, RDS data (instances stopped), ECR/images, secrets, logs, snapshots, and remote S3 state.\n'
  printf 'Warning: stopped RDS instances restart automatically after seven consecutive days. Storage, backups, logs, ECR, and secrets may still cost money.\n'
}
resume() {
  load_runtime_variables
  initialize_terraform
  python3 "$ROOT_DIR/scripts/ops_capacity.py" verify --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json"
  python3 "$ROOT_DIR/scripts/ops_capacity.py" assert-stopped --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json"
  create_and_review_plan resume-network
  if [[ "${PREVIEW_ONLY:-false}" == true ]]; then
    phase resume NETWORK_PREVIEW
    log "Network preview only. Full service plan requires actual network IDs."
    return
  fi
  confirm_exact "RESUME ${PROJECT_NAME}-${ENVIRONMENT} $EXPECTED_AWS_ACCOUNT_ID"
  phase resume APPROVED
  python3 "$ROOT_DIR/scripts/release_plan_gate.py" resume-network "$SECRET_DIR/terraform-ops-resume-network.tfplan" "$SECRET_DIR/terraform-ops-resume-network.json"
  sha256sum -c "$SECRET_DIR/terraform-ops-resume-network.tfplan.sha256"
  terraform apply -input=false -auto-approve "$SECRET_DIR/terraform-ops-resume-network.tfplan"
  phase resume NETWORK_APPLIED
  # Do not proceed from a targeted plan alone. Refresh a FULL plan now that
  # network IDs exist; reject any further network mutation or unrelated drift.
  create_and_review_plan resume-services
  python3 "$ROOT_DIR/scripts/release_plan_gate.py" resume-services "$SECRET_DIR/terraform-ops-resume-services.tfplan" "$SECRET_DIR/terraform-ops-resume-services.json"
  sha256sum -c "$SECRET_DIR/terraform-ops-resume-services.tfplan.sha256"
  terraform apply -input=false -auto-approve "$SECRET_DIR/terraform-ops-resume-services.tfplan"
  phase resume SERVICES_ATTACHED
  aws ecs wait services-stable --cluster "$CLUSTER" --services "${PROJECT_NAME}-${ENVIRONMENT}-frontend" "${PROJECT_NAME}-${ENVIRONMENT}-backend" "${PROJECT_NAME}-${ENVIRONMENT}-monitoring" --region "$AWS_REGION"
  python3 "$ROOT_DIR/scripts/ops_capacity.py" assert-stopped --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json"
  start_database_for_resume "$APP_DB"
  start_database_for_resume "$MONITORING_DB"
  wait_for_database_available "$APP_DB"
  wait_for_database_available "$MONITORING_DB"
  phase resume DATABASES_AVAILABLE
  start_all_workloads
  phase resume WORKLOADS_STARTED
  local app_url grafana_url
  app_url="$(terraform output -raw alb_application_url)"
  grafana_url="$(terraform output -raw grafana_url)"
  local health_mode=0
  python3 "$ROOT_DIR/scripts/ops_capacity.py" all-running --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json" || health_mode=$?
  [[ "$health_mode" == 0 || "$health_mode" == 3 ]] || fail "Invalid capacity evidence"
  if [[ "$health_mode" == 0 ]]; then
    bash "$ROOT_DIR/scripts/nova-healthcheck.sh"
    bash "$ROOT_DIR/scripts/verify-monitoring-deploy.sh"
  else
    log "Capacity restored; full health acceptance pending for intentionally stopped services."
  fi
  python3 "$ROOT_DIR/scripts/ops_capacity.py" archive --account "$EXPECTED_AWS_ACCOUNT_ID" --file "$SECRET_DIR/ops-capacity.json"
  if [[ "$health_mode" == 3 ]]; then
    phase resume PARTIAL_INTENTIONAL_STOP
    log "Capacity restored; full health acceptance not performed."
    return 2
  fi
  phase resume COMPLETE
  log "NOVA environment restored"
  printf '\nApplication: %s\n' "$app_url"
  printf 'Grafana:     %s\n' "$grafana_url"
  printf '\nVerify current state with: make ops ACTION=overview\n'
}
main() {
  MODE="${1:-}"
  PREVIEW_ONLY=false
  case "${2:-}" in
    "") ;;
    --preview) PREVIEW_ONLY=true ;;
    *) fail "Unknown option" ;;
  esac
  [[ $# -le 2 ]] || fail "Too many arguments"
  case "$MODE" in
    shutdown) shutdown ;;
    resume) resume ;;
    *) printf 'Usage: %s shutdown|resume [--preview]\n' "$0" >&2; exit 2 ;;
  esac
}
main "$@"
