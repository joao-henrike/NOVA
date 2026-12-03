#!/usr/bin/env bash
# First-pass local destroy/audit pipeline for CloudStart/NOVA development.
# It destroys each configured Terraform state, stops this checkout's Compose
# stacks, then inventories AWS leftovers. It does not delete untracked AWS
# resources through direct service APIs; these are reported explicitly.
set -uo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
CONFIG_ENV="${NOVA_CONFIG_ENV:-$ROOT_DIR/config/dev.env}"
export NOVA_CONFIG_ENV="$CONFIG_ENV"
[[ -f "$CONFIG_ENV" ]] || { echo "Missing $CONFIG_ENV" >&2; exit 2; }
# shellcheck disable=SC1091
source "$CONFIG_ENV"
export PATH="$ROOT_DIR/.tools/bin:$PATH"
: "${AWS_REGION:=us-east-1}"
: "${EXPECTED_AWS_ACCOUNT_ID:=}"
: "${TF_STATE_BUCKET:=}"
: "${TF_STATE_KEY:=cloudstart/dev/terraform.tfstate}"
: "${LEGACY_TF_STATE_KEYS:=}"
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION" AWS_PAGER=""
# Values loaded from dev.env must propagate to snapshot/secret child scripts.
# A sourced shell variable is otherwise unavailable to bash subprocesses.
export EXPECTED_AWS_ACCOUNT_ID TF_STATE_BUCKET TF_STATE_KEY LEGACY_TF_STATE_KEYS

INVENTORY_ONLY=false
DELETE_PROJECT_SECRETS=false
case "${1:-}" in
  "") ;;
  --inventory-only) INVENTORY_ONLY=true ;;
  --delete-project-secrets) DELETE_PROJECT_SECRETS=true ;;
  *) echo "Usage: $0 [--inventory-only|--delete-project-secrets]" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo "Only one mode is supported." >&2; exit 2; }

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT_DIR="$ROOT_DIR/.deploy/destroy-all-$STAMP"
WORK_DIR="$REPORT_DIR/work"
LOG_FILE="$REPORT_DIR/destroy-all.log"
RESULTS_FILE="$REPORT_DIR/results.tsv"
BEFORE_FILE="$REPORT_DIR/inventory-before.txt"
AFTER_FILE="$REPORT_DIR/inventory-after.txt"
mkdir -p "$WORK_DIR"
chmod 700 "$ROOT_DIR/.deploy" "$REPORT_DIR" "$WORK_DIR"
: > "$LOG_FILE"
printf 'step\tresult\texit_code\n' > "$RESULTS_FILE"
FAILED_STEPS=0
INVENTORY_COMPLETE=false
REMAINING_COUNT=-1

log() { printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$LOG_FILE"; }
run_step() {
  local label="$1"; shift
  local rc
  log "START: $label"
  "$@" 2>&1 | tee -a "$LOG_FILE"
  rc=${PIPESTATUS[0]}
  if [[ "$rc" -eq 0 ]]; then
    printf '%s\tPASS\t0\n' "$label" >> "$RESULTS_FILE"
    log "PASS: $label"
  else
    printf '%s\tFAIL\t%s\n' "$label" "$rc" >> "$RESULTS_FILE"
    FAILED_STEPS=$((FAILED_STEPS + 1))
    log "FAIL: $label (exit=$rc); continuing."
  fi
  return "$rc"
}
for cmd in aws terraform jq python3; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Required command not found: $cmd" >&2; exit 2; }
done
[[ -n "$EXPECTED_AWS_ACCOUNT_ID" && -n "$TF_STATE_BUCKET" ]] || { echo "Missing AWS account/bucket in config/dev.env" >&2; exit 2; }

IDENTITY="$(aws sts get-caller-identity --output json)" || { echo "AWS authentication failed." >&2; exit 2; }
ACTUAL_ACCOUNT="$(jq -r '.Account' <<< "$IDENTITY")"
CALLER_ARN="$(jq -r '.Arn' <<< "$IDENTITY")"
[[ "$ACTUAL_ACCOUNT" == "$EXPECTED_AWS_ACCOUNT_ID" ]] || { echo "AWS account mismatch: expected $EXPECTED_AWS_ACCOUNT_ID, got $ACTUAL_ACCOUNT." >&2; exit 2; }
aws s3api head-bucket --bucket "$TF_STATE_BUCKET" --region "$AWS_REGION" >/dev/null 2>&1 || { echo "Cannot access Terraform state bucket $TF_STATE_BUCKET." >&2; exit 2; }

log "Scope: cloudstart/dev, account=$ACTUAL_ACCOUNT region=$AWS_REGION caller=$CALLER_ARN"
log "Report directory: $REPORT_DIR"
log "Terraform backend bucket remains in place so a future deployment can use it."

inventory_aws() {
  local data
  echo "ACCOUNT=$ACTUAL_ACCOUNT REGION=$AWS_REGION PROJECT=cloudstart ENVIRONMENT=dev"
  echo "STATE_BUCKET_PRESERVED=$TF_STATE_BUCKET"
  echo "STATE_KEYS=$TF_STATE_KEY,${LEGACY_TF_STATE_KEYS}"
  echo
  echo "=== Tagged resources (Project=cloudstart, Environment=dev) ==="
  aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=cloudstart Key=Environment,Values=dev --resources-per-page 100 --output json 2>/dev/null |
    jq -r '.ResourceTagMappingList[]? | [.ResourceARN,((.Tags // [])|map(.Key+"="+.Value)|join(","))] | @tsv' || echo "[tag inventory query unavailable]"
  echo
  echo "=== ECS clusters/services/tasks ==="
  data="$(aws ecs list-clusters --output json 2>/dev/null || printf '{"clusterArns":[]}')"
  while IFS= read -r cluster; do
    [[ -n "$cluster" ]] || continue
    echo "CLUSTER $cluster"
    aws ecs list-services --cluster "$cluster" --output json 2>/dev/null | jq -r '.serviceArns[]? | "SERVICE "+.' || true
    aws ecs list-tasks --cluster "$cluster" --desired-status RUNNING --output json 2>/dev/null | jq -r '.taskArns[]? | "RUNNING_TASK "+.' || true
  done < <(jq -r '.clusterArns[]? | select(contains("cloudstart-dev"))' <<< "$data")
  echo
  echo "=== Load balancers and target groups ==="
  aws elbv2 describe-load-balancers --output json 2>/dev/null | jq -r '.LoadBalancers[]? | select(.LoadBalancerName|startswith("cloudstart-dev")) | [.LoadBalancerName,.LoadBalancerArn,.State.Code] | @tsv' || true
  aws elbv2 describe-target-groups --output json 2>/dev/null | jq -r '.TargetGroups[]? | select(.TargetGroupName|startswith("cloudstart-dev")) | [.TargetGroupName,.TargetGroupArn,.VpcId] | @tsv' || true
  echo
  echo "=== RDS / DB subnet groups / manual snapshots ==="
  aws rds describe-db-instances --output json 2>/dev/null | jq -r '.DBInstances[]? | select(.DBInstanceIdentifier|startswith("cloudstart-dev")) | [.DBInstanceIdentifier,.DBInstanceStatus] | @tsv' || true
  aws rds describe-db-clusters --output json 2>/dev/null | jq -r '.DBClusters[]? | select(.DBClusterIdentifier|startswith("cloudstart-dev")) | [.DBClusterIdentifier,.Status] | @tsv' || true
  aws rds describe-db-subnet-groups --output json 2>/dev/null | jq -r '.DBSubnetGroups[]? | select(.DBSubnetGroupName|startswith("cloudstart-dev")) | .DBSubnetGroupName' || true
  aws rds describe-db-snapshots --snapshot-type manual --output json 2>/dev/null | jq -r '.DBSnapshots[]? | select(.DBSnapshotIdentifier|startswith("cloudstart-dev")) | .DBSnapshotIdentifier' || true
  echo
  echo "=== ECR / Secrets Manager / IAM / logs ==="
  aws ecr describe-repositories --output json 2>/dev/null | jq -r '.repositories[]? | select(.repositoryName|startswith("cloudstart-dev")) | [.repositoryName,.repositoryArn] | @tsv' || true
  aws secretsmanager list-secrets --output json 2>/dev/null | jq -r '.SecretList[]? | select((.Name|startswith("cloudstart-dev/")) or (.Name|startswith("cloudstart-dev-"))) | [.Name,.ARN] | @tsv' || true
  aws iam list-roles --output json 2>/dev/null | jq -r '.Roles[]? | select(.RoleName|startswith("cloudstart-dev-")) | [.RoleName,.Arn] | @tsv' || true
  aws logs describe-log-groups --output json 2>/dev/null | jq -r '.logGroups[]? | select((.logGroupName|startswith("/ecs/cloudstart-dev")) or (.logGroupName|startswith("cloudstart-dev"))) | [.logGroupName,(.storedBytes // 0)] | @tsv' || true
  echo
  echo "=== Lambda / SSM parameters ==="
  aws lambda list-functions --output json 2>/dev/null | jq -r '.Functions[]? | select(.FunctionName|startswith("cloudstart-dev-")) | [.FunctionName,.FunctionArn] | @tsv' || true
  aws ssm describe-parameters --output json 2>/dev/null | jq -r '.Parameters[]? | select((.Name|startswith("/cloudstart-dev/")) or (.Name|startswith("/cloudstart/dev/"))) | .Name' || true
  echo
  echo "=== EC2 instances / EIPs / EBS volumes ==="
  aws ec2 describe-addresses --output json 2>/dev/null | jq -r '.Addresses[]? | select(any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev-nat-eip"))) or (any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev"))) | [.AllocationId,(.AssociationId // ""),(.PublicIp // "")] | @tsv' || true
  aws ec2 describe-instances --output json 2>/dev/null | jq -r '.Reservations[].Instances[]? | select(.State.Name!="terminated") | select(any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | [.InstanceId,.State.Name] | @tsv' || true
  aws ec2 describe-volumes --output json 2>/dev/null | jq -r '.Volumes[]? | select(.State!="deleted") | select((any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev")) or any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | [.VolumeId,.State,.Size] | @tsv' || true
  echo
  echo "=== VPCs / NAT / subnets / ENIs ==="
  data="$(aws ec2 describe-vpcs --output json 2>/dev/null || printf '{"Vpcs":[]}')"
  jq -r '.Vpcs[]? | select((any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev")) or any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | [.VpcId,.CidrBlock] | @tsv' <<< "$data"
  while IFS= read -r vpc; do
    [[ -n "$vpc" ]] || continue
    aws ec2 describe-nat-gateways --filter "Name=vpc-id,Values=$vpc" --output json 2>/dev/null | jq -r '.NatGateways[]? | select(.State!="deleted" and .State!="failed") | ["NAT",.NatGatewayId,.State] | @tsv' || true
    aws ec2 describe-subnets --filters "Name=vpc-id,Values=$vpc" --output json 2>/dev/null | jq -r '.Subnets[]? | ["SUBNET",.SubnetId,.CidrBlock] | @tsv' || true
    aws ec2 describe-network-interfaces --filters "Name=vpc-id,Values=$vpc" --output json 2>/dev/null | jq -r '.NetworkInterfaces[]? | ["ENI",.NetworkInterfaceId,.Status,(.Description//"")] | @tsv' || true
  done < <(jq -r '.Vpcs[]? | select((any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev")) or any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | .VpcId' <<< "$data")
  echo
  echo "=== Local Docker Compose ==="
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    docker compose -f docker-compose.yml ps -a 2>&1 || true
    docker compose -f docker-compose.monitoring.yml ps -a 2>&1 || true
    docker ps -a --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" --format 'CONTAINER {{.ID}} {{.Names}} {{.Status}}' 2>&1 || true
  else echo "Docker daemon unavailable."; fi
}

if [[ "$INVENTORY_ONLY" == true ]]; then
  log "Inventory-only mode; no deletion."
  inventory_aws | tee "$BEFORE_FILE"
  echo "Inventory saved to $BEFORE_FILE"
  exit 0
fi

cat <<EOF

DESTRUCTIVE OPERATION — CLOUDSTART/NOVA DEV
Account: $ACTUAL_ACCOUNT
Region : $AWS_REGION
Will run Terraform destroy for all configured states and remove the local
Compose stacks/volumes in this checkout. The Terraform state bucket is kept.
EOF
CONFIRM="DESTROY cloudstart $ACTUAL_ACCOUNT $AWS_REGION"
if [[ "$DELETE_PROJECT_SECRETS" == true ]]; then
  CONFIRM="$CONFIRM DELETE_SECRETS"
fi
read -r -p "Type exactly '$CONFIRM' to continue: " answer
[[ "$answer" == "$CONFIRM" ]] || { log "Confirmation mismatch; no deletion performed."; exit 2; }

log "Stage 0: pre-destroy inventory."
inventory_aws | tee "$BEFORE_FILE"
TF_VAR_grafana_admin_password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export TF_VAR_grafana_admin_password TF_PLUGIN_CACHE_DIR="$REPORT_DIR/plugin-cache"
mkdir -p "$TF_PLUGIN_CACHE_DIR"
printf 'plugin_cache_dir = "%s"\n' "$TF_PLUGIN_CACHE_DIR" > "$REPORT_DIR/terraformrc"
export TF_CLI_CONFIG_FILE="$REPORT_DIR/terraformrc"

declare -a STATE_KEYS=("$TF_STATE_KEY")
if [[ -n "$LEGACY_TF_STATE_KEYS" ]]; then
  IFS=',' read -r -a LEGACY_KEYS <<< "$LEGACY_TF_STATE_KEYS"
  for key in "${LEGACY_KEYS[@]}"; do
    [[ -n "$key" ]] || continue
    found=false
    for existing in "${STATE_KEYS[@]}"; do [[ "$existing" == "$key" ]] && found=true; done
    [[ "$found" == true ]] || STATE_KEYS+=("$key")
  done
fi

log "Stage 1: Fail-closed snapshots of both RDS instances before Terraform destroy."
if ! bash "$ROOT_DIR/scripts/snapshot-rds-before-destroy.sh" 2>&1 |
   tee "$REPORT_DIR/snapshots-preserved.txt" | tee -a "$LOG_FILE"; then
  log "Snapshot preparation failed. No Terraform destroy attempted."
  exit 1
fi

log "Stage 2: Terraform destroy across current and legacy states."
idx=0
for key in "${STATE_KEYS[@]}"; do
  idx=$((idx + 1))
  err="$WORK_DIR/state-$idx.err"
  if aws s3api head-object --bucket "$TF_STATE_BUCKET" --key "$key" --region "$AWS_REGION" >/dev/null 2>"$err"; then
    safe_key="$(printf '%s' "$key" | tr '/:' '__')"
    data_dir="$WORK_DIR/tfdata-$safe_key"
    mkdir -p "$data_dir"
    if run_step "terraform_init_$idx" env TF_DATA_DIR="$data_dir" terraform init -backend-config="bucket=$TF_STATE_BUCKET" -backend-config="region=$AWS_REGION" -backend-config="key=$key" -reconfigure -input=false -no-color; then
      run_step "terraform_destroy_$idx" env TF_DATA_DIR="$data_dir" terraform destroy -var-file=config/dev.tfvars -var='deploy_application=false' -input=false -auto-approve -lock-timeout=5m -no-color || true
    fi
  elif grep -Eqi '404|Not Found|NoSuchKey|not found' "$err"; then
    log "No current state object at $key; skipping."
  else
    log "FAIL: could not inspect remote state $key; refusing a clean outcome."
    cat "$err" | tee -a "$LOG_FILE"
    printf 'state_inspection_%s\tFAIL\t1\n' "$idx" >> "$RESULTS_FILE"
    FAILED_STEPS=$((FAILED_STEPS + 1))
  fi
done

if [[ "$DELETE_PROJECT_SECRETS" == true ]]; then
  if [[ "$FAILED_STEPS" -eq 0 ]]; then
    log "Stage 3: optional scheduled deletion of three exact application secrets."
    run_step "delete_project_secrets" bash "$ROOT_DIR/scripts/delete-project-secrets.sh" || true
  else
    log "Skipping application secret deletion because state/terraform steps failed."
  fi
fi

log "Stage 4: local Docker Compose teardown."
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  run_step "local_application_compose_down" docker compose -f docker-compose.yml down --volumes --remove-orphans || true
  run_step "local_monitoring_compose_down" docker compose -f docker-compose.monitoring.yml down --volumes --remove-orphans || true
  containers="$(docker ps -aq --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" 2>/dev/null || true)"
  [[ -z "$containers" ]] || run_step "remove_repo_containers" docker rm -f $containers || true
  networks="$(docker network ls -q --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" 2>/dev/null || true)"
  [[ -z "$networks" ]] || run_step "remove_repo_networks" docker network rm $networks || true
  volumes="$(docker volume ls -q --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" 2>/dev/null || true)"
  [[ -z "$volumes" ]] || run_step "remove_repo_volumes" docker volume rm $volumes || true
  images="$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -E '^(cloudstart/(frontend|backend)):' || true)"
  while IFS= read -r image; do
    [[ -n "$image" ]] || continue
    run_step "remove_project_image_$image" docker image rm -f "$image" || true
  done <<< "$images"
else
  log "Docker daemon unavailable; local Docker cleanup could not be verified."
  printf 'local_docker_daemon\tFAIL\t127\n' >> "$RESULTS_FILE"
  FAILED_STEPS=$((FAILED_STEPS + 1))
fi

log "Stage 5: independent AWS post-destroy inventory."
inventory_aws | tee "$AFTER_FILE"

scope_resources() {
  local data
  data="$(aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=cloudstart Key=Environment,Values=dev --resources-per-page 100 --output json)" || return 1
  jq -r '.ResourceTagMappingList[]?.ResourceARN | select((test(":snapshot:cloudstart-dev-(db|monitoring-db)-pre-destroy-[0-9]+$") or test(":secret:cloudstart-dev/(database/(runtime|migrator)|backend/authentication)(-[A-Za-z0-9]+)?$")) | not)' <<< "$data"
  data="$(aws ecs list-clusters --output json)" || return 1
  jq -r '.clusterArns[]? | select(contains("cloudstart-dev"))' <<< "$data"
  data="$(aws elbv2 describe-load-balancers --output json)" || return 1
  jq -r '.LoadBalancers[]? | select(.LoadBalancerName|startswith("cloudstart-dev")) | .LoadBalancerArn' <<< "$data"
  data="$(aws elbv2 describe-target-groups --output json)" || return 1
  jq -r '.TargetGroups[]? | select(.TargetGroupName|startswith("cloudstart-dev")) | .TargetGroupArn' <<< "$data"
  data="$(aws rds describe-db-instances --output json)" || return 1
  jq -r '.DBInstances[]? | select(.DBInstanceIdentifier|startswith("cloudstart-dev")) | .DBInstanceIdentifier' <<< "$data"
  data="$(aws rds describe-db-clusters --output json)" || return 1
  jq -r '.DBClusters[]? | select(.DBClusterIdentifier|startswith("cloudstart-dev")) | .DBClusterIdentifier' <<< "$data"
  data="$(aws rds describe-db-subnet-groups --output json)" || return 1
  jq -r '.DBSubnetGroups[]? | select(.DBSubnetGroupName|startswith("cloudstart-dev")) | .DBSubnetGroupName' <<< "$data"
  data="$(aws ecr describe-repositories --output json)" || return 1
  jq -r '.repositories[]? | select(.repositoryName|startswith("cloudstart-dev")) | .repositoryArn' <<< "$data"
  data="$(aws secretsmanager list-secrets --output json)" || return 1
  jq -r '.SecretList[]? | select((.Name|startswith("cloudstart-dev/")) or (.Name|startswith("cloudstart-dev-"))) | select(.Name != "cloudstart-dev/database/runtime" and .Name != "cloudstart-dev/database/migrator" and .Name != "cloudstart-dev/backend/authentication") | .ARN' <<< "$data"
  data="$(aws iam list-roles --output json)" || return 1
  jq -r '.Roles[]? | select(.RoleName|startswith("cloudstart-dev-")) | .Arn' <<< "$data"
  data="$(aws lambda list-functions --output json)" || return 1
  jq -r '.Functions[]? | select(.FunctionName|startswith("cloudstart-dev-")) | .FunctionArn' <<< "$data"
  data="$(aws ssm describe-parameters --output json)" || return 1
  jq -r '.Parameters[]? | select((.Name|startswith("/cloudstart-dev/")) or (.Name|startswith("/cloudstart/dev/"))) | .Name' <<< "$data"
  data="$(aws rds describe-db-snapshots --snapshot-type manual --output json)" || return 1
  jq -r '.DBSnapshots[]? | select(.DBSnapshotIdentifier|startswith("cloudstart-dev")) | select((.DBSnapshotIdentifier|test("^cloudstart-dev-(db|monitoring-db)-pre-destroy-[0-9]+$"))|not) | .DBSnapshotIdentifier' <<< "$data"
  data="$(aws logs describe-log-groups --output json)" || return 1
  jq -r '.logGroups[]? | select((.logGroupName|startswith("/ecs/cloudstart-dev")) or (.logGroupName|startswith("cloudstart-dev"))) | .logGroupName' <<< "$data"
  data="$(aws ec2 describe-vpcs --output json)" || return 1
  jq -r '.Vpcs[]? | select((any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev")) or any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | .VpcId' <<< "$data"
  data="$(aws ec2 describe-addresses --output json)" || return 1
  jq -r '.Addresses[]? | select(any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev-nat-eip"))) or (any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev"))) | .AllocationId' <<< "$data"
  data="$(aws ec2 describe-nat-gateways --output json)" || return 1
  jq -r '.NatGateways[]? | select(.State!="deleted" and .State!="failed") | select(any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev-nat")))) | .NatGatewayId' <<< "$data"
  data="$(aws ec2 describe-instances --output json)" || return 1
  jq -r '.Reservations[].Instances[]? | select(.State.Name!="terminated") | select(any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | .InstanceId' <<< "$data"
  data="$(aws ec2 describe-volumes --output json)" || return 1
  jq -r '.Volumes[]? | select(.State!="deleted") | select((any(.Tags[]?;.Key=="Project" and .Value=="cloudstart") and any(.Tags[]?;.Key=="Environment" and .Value=="dev")) or any(.Tags[]?;.Key=="Name" and (.Value|startswith("cloudstart-dev")))) | .VolumeId' <<< "$data"
  data="$(aws ec2 describe-network-interfaces --output json)" || return 1
  jq -r '.NetworkInterfaces[]? | select(.Status!="deleted") | select((any(.TagSet[]?;.Key=="Project" and .Value=="cloudstart") and any(.TagSet[]?;.Key=="Environment" and .Value=="dev")) or ((.Description // "")|test("cloudstart-dev";"i"))) | .NetworkInterfaceId' <<< "$data"
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    docker ps -aq --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" | sed 's/^/LOCAL_CONTAINER /'
    docker network ls -q --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" | sed 's/^/LOCAL_NETWORK /'
    docker volume ls -q --filter "label=com.docker.compose.project.working_dir=$ROOT_DIR" | sed 's/^/LOCAL_VOLUME /'
  else
    echo "LOCAL_DOCKER_INVENTORY_UNAVAILABLE"
    return 1
  fi
}
if scope_resources > "$WORK_DIR/remaining-raw.txt"; then
  sort -u "$WORK_DIR/remaining-raw.txt" > "$WORK_DIR/remaining.txt"
  INVENTORY_COMPLETE=true
  REMAINING_COUNT="$(grep -cve '^$' "$WORK_DIR/remaining.txt" || true)"
else
  log "A final inventory API failed."
fi

log "FINAL: failed_steps=$FAILED_STEPS remaining_scoped_resources=$REMAINING_COUNT inventory_complete=$INVENTORY_COMPLETE"
log "Intentionally preserved: S3 state backend and manual RDS snapshots. Three external app secrets are preserved unless explicit deletion is requested."
log "Before: $BEFORE_FILE"
log "After: $AFTER_FILE"
log "Log: $LOG_FILE"
log "Results: $RESULTS_FILE"
if [[ "$INVENTORY_COMPLETE" == true && "$REMAINING_COUNT" -eq 0 && "$FAILED_STEPS" -eq 0 ]]; then
  log "Final scan is clean. Removing current empty state objects via S3 delete markers; previous versions remain recoverable."
  idx=0
  for key in "${STATE_KEYS[@]}"; do
    idx=$((idx + 1))
    if aws s3api head-object --bucket "$TF_STATE_BUCKET" --key "$key" --region "$AWS_REGION" >/dev/null 2>&1; then
      run_step "remove_current_empty_state_$idx" aws s3api delete-object --bucket "$TF_STATE_BUCKET" --key "$key" --region "$AWS_REGION" || true
    fi
  done
fi

if [[ "$INVENTORY_COMPLETE" != true || "$REMAINING_COUNT" -ne 0 || "$FAILED_STEPS" -ne 0 ]]; then
  echo
  echo "DESTROY/AUDIT INCOMPLETE: AWS resources outside known Terraform states may remain."
  [[ -f "$WORK_DIR/remaining.txt" ]] && cat "$WORK_DIR/remaining.txt"
  echo "Review report: $REPORT_DIR"
  exit 1
fi
echo
echo "Terraform-managed resources were destroyed, local Compose stacks were removed, and the post-scan found no *unexpected* scoped leftovers."
echo "Preserved: S3 backend $TF_STATE_BUCKET and manual RDS snapshots (see snapshots-preserved.txt)."
echo "Application secrets: $([[ "$DELETE_PROJECT_SECRETS" == true ]] && echo 'deletion scheduled (7-day recovery)' || echo 'preserved by default')."
echo "Current state keys were hidden; versioned history remains recoverable."
echo "Report: $REPORT_DIR"
