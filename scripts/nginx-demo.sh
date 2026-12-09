#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TFVARS="$ROOT_DIR/config/dev.tfvars"
STATE_FILE="$ROOT_DIR/.deploy/nginx-demo-state.json"
LOCK_FILE="$ROOT_DIR/.deploy/nginx-demo.lock"

require() {
  command -v "$1" >/dev/null 2>&1 || { echo "Missing command: $1" >&2; exit 1; }
}

read_tfvar() {
  local key="$1" fallback="$2" value=""
  if [[ -f "$TFVARS" ]]; then
    value="$(awk -v k="$key" '$1==k && $2=="=" {
      $1=""; $2=""; sub(/^[[:space:]]+/, ""); gsub(/^"|"$/, ""); print; exit
    }' "$TFVARS")"
  fi
  printf '%s' "${value:-$fallback}"
}

load_config() {
  local env_file=""
  if [[ -n "${NOVA_CONFIG_ENV:-}" ]]; then
    env_file="$NOVA_CONFIG_ENV"
  elif [[ -f "$ROOT_DIR/config/dev.env" ]]; then
    env_file="$ROOT_DIR/config/dev.env"
  else
    local candidates=("$ROOT_DIR"/.deploy/account-*.env)
    if (("${#candidates[@]}" == 1)); then
      env_file="${candidates[0]}"
    else
      echo "Set NOVA_CONFIG_ENV to the intended account config file." >&2
      exit 2
    fi
  fi
  [[ -f "$env_file" ]] || { echo "Missing AWS config: $env_file" >&2; exit 2; }
  set -a
  # shellcheck disable=SC1090
  source "$env_file"
  set +a

  REGION="${AWS_REGION:-}"
  EXPECTED_ACCOUNT="${EXPECTED_AWS_ACCOUNT_ID:-}"
  PROJECT="$(read_tfvar project_name cloudstart)"
  ENVIRONMENT="$(read_tfvar environment dev)"
  CLUSTER="${PROJECT}-${ENVIRONMENT}-cluster"
  SERVICE="${PROJECT}-${ENVIRONMENT}-frontend"
  [[ "$REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || { echo "AWS_REGION is missing or invalid." >&2; exit 2; }
  [[ "$EXPECTED_ACCOUNT" =~ ^[0-9]{12}$ ]] || { echo "EXPECTED_AWS_ACCOUNT_ID is missing or invalid." >&2; exit 2; }
}

preflight() {
  require aws
  require jq
  require flock
  load_config
  local actual
  actual="$(aws sts get-caller-identity --query Account --output text --region "$REGION")"
  [[ "$actual" == "$EXPECTED_ACCOUNT" ]] || {
    echo "Wrong AWS account: expected $EXPECTED_ACCOUNT, received $actual. No changes made." >&2
    exit 2
  }
  printf 'AWS account %s | %s | %s/%s\n' "$actual" "$REGION" "$PROJECT" "$ENVIRONMENT"
}

lock_state() {
  mkdir -p "$ROOT_DIR/.deploy"
  chmod 700 "$ROOT_DIR/.deploy"
  exec 9>"$LOCK_FILE"
  chmod 600 "$LOCK_FILE"
  flock -n 9 || { echo "Another Nginx demo operation is already changing the frontend." >&2; exit 1; }
}

release_lock() {
  flock -u 9 || true
}

duration_seconds() {
  local value="$1" amount unit
  if [[ "$value" =~ ^([1-9][0-9]*)(s|m)$ ]]; then
    amount="${BASH_REMATCH[1]}"
    unit="${BASH_REMATCH[2]}"
  else
    echo "Duration must use a format such as 180s or 3m." >&2
    return 2
  fi
  if [[ "$unit" == m ]]; then amount=$((amount * 60)); fi
  (( amount >= 1 && amount <= 900 )) || {
    echo "Demo duration must be between 1 second and 15 minutes." >&2
    return 2
  }
  printf '%s' "$amount"
}

restore_service() {
  [[ -s "$STATE_FILE" ]] || {
    echo "No active Nginx demo shutdown; nothing to restore."
    return 0
  }

  lock_state
  if [[ ! -s "$STATE_FILE" ]]; then
    release_lock
    echo "Nginx demo was already restored."
    return 0
  fi

  local account region cluster service desired minimum maximum suspended
  account="$(jq -r '.account' "$STATE_FILE")"
  region="$(jq -r '.region' "$STATE_FILE")"
  cluster="$(jq -r '.cluster' "$STATE_FILE")"
  service="$(jq -r '.service' "$STATE_FILE")"
  desired="$(jq -r '.desired_count' "$STATE_FILE")"
  minimum="$(jq -r '.min_capacity' "$STATE_FILE")"
  maximum="$(jq -r '.max_capacity' "$STATE_FILE")"
  suspended="$(jq -c '.suspended_state' "$STATE_FILE")"

  if [[ "$account" != "$EXPECTED_ACCOUNT" || "$region" != "$REGION" ||
        "$cluster" != "$CLUSTER" || "$service" != "$SERVICE" ]]; then
    release_lock
    echo "Saved recovery state does not match this account/cluster/service. Refusing to restore the wrong target." >&2
    return 1
  fi
  [[ "$desired" =~ ^[1-9][0-9]*$ && "$minimum" =~ ^[0-9]+$ &&
     "$maximum" =~ ^[1-9][0-9]*$ ]] || {
    release_lock
    echo "Saved recovery state is invalid; keeping it for manual review." >&2
    return 1
  }

  echo "Restoring frontend desired count to $desired..."
  aws ecs update-service --cluster "$cluster" --service "$service" \
    --desired-count "$desired" --region "$region" >/dev/null
  aws ecs wait services-stable --cluster "$cluster" --services "$service" --region "$region"

  echo "Restoring Application Auto Scaling bounds and suspension settings..."
  aws application-autoscaling register-scalable-target \
    --service-namespace ecs \
    --resource-id "service/$cluster/$service" \
    --scalable-dimension ecs:service:DesiredCount \
    --min-capacity "$minimum" \
    --max-capacity "$maximum" \
    --suspended-state "$suspended" \
    --region "$region" >/dev/null

  rm -f "$STATE_FILE"
  release_lock
  echo "Frontend restored. Original desired count and autoscaling settings are back."
}

on_interrupt() {
  trap - INT TERM
  release_lock
  echo "\nInterrupt received. Attempting immediate frontend recovery..." >&2
  restore_service || echo "AUTORECOVERY NEEDS ATTENTION: run scripts/nginx-demo.sh up" >&2
  exit 130
}

start_demo() {
  local duration="$1" service_json scalable_json desired running status
  local minimum maximum suspended tmp
  duration="$(duration_seconds "$duration")"
  preflight
  lock_state
  [[ ! -e "$STATE_FILE" ]] || {
    release_lock
    echo "An Nginx demo shutdown is already active. Run: bash scripts/nginx-demo.sh up" >&2
    return 1
  }

  service_json="$(aws ecs describe-services --cluster "$CLUSTER" --services "$SERVICE" --region "$REGION" --output json)"
  [[ "$(jq -r '.services | length' <<<"$service_json")" == 1 ]] || {
    release_lock; echo "ECS frontend service not found; no changes made." >&2; return 1;
  }
  status="$(jq -r '.services[0].status' <<<"$service_json")"
  desired="$(jq -r '.services[0].desiredCount' <<<"$service_json")"
  running="$(jq -r '.services[0].runningCount' <<<"$service_json")"
  [[ "$status" == ACTIVE && "$desired" =~ ^[1-9][0-9]*$ && "$running" -gt 0 ]] || {
    release_lock; echo "Frontend must be ACTIVE with at least one running task before the demo." >&2; return 1;
  }
  [[ "$(jq -r '.services[0].loadBalancers | length' <<<"$service_json")" -gt 0 ]] || {
    release_lock; echo "Frontend has no ALB target attachment; refusing a misleading availability demo." >&2; return 1;
  }

  scalable_json="$(aws application-autoscaling describe-scalable-targets \
    --service-namespace ecs \
    --resource-ids "service/$CLUSTER/$SERVICE" \
    --region "$REGION" --output json)"
  [[ "$(jq -r '.ScalableTargets | length' <<<"$scalable_json")" == 1 ]] || {
    release_lock; echo "Frontend autoscaling target not found; no changes made." >&2; return 1;
  }
  minimum="$(jq -r '.ScalableTargets[0].MinCapacity' <<<"$scalable_json")"
  maximum="$(jq -r '.ScalableTargets[0].MaxCapacity' <<<"$scalable_json")"
  suspended="$(jq -c '.ScalableTargets[0].SuspendedState // {
    DynamicScalingInSuspended:false,
    DynamicScalingOutSuspended:false,
    ScheduledScalingSuspended:false
  }' <<<"$scalable_json")"
  [[ "$minimum" =~ ^[0-9]+$ && "$maximum" =~ ^[1-9][0-9]*$ ]] || {
    release_lock; echo "Autoscaling bounds are invalid; no changes made." >&2; return 1;
  }

  tmp="$(mktemp "$ROOT_DIR/.deploy/nginx-demo-state.XXXXXX")"
  jq -n \
    --arg account "$EXPECTED_ACCOUNT" --arg region "$REGION" \
    --arg cluster "$CLUSTER" --arg service "$SERVICE" \
    --argjson desired "$desired" --argjson minimum "$minimum" \
    --argjson maximum "$maximum" --argjson suspended "$suspended" \
    --arg started "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    '{schema:1,account:$account,region:$region,cluster:$cluster,service:$service,
      desired_count:$desired,min_capacity:$minimum,max_capacity:$maximum,
      suspended_state:$suspended,started_at_utc:$started}' > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$STATE_FILE"

  trap on_interrupt INT TERM
  echo "Suspending frontend autoscaling and setting the ECS desired count to zero..."
  local demo_suspended='{"DynamicScalingInSuspended":true,"DynamicScalingOutSuspended":true,"ScheduledScalingSuspended":true}'
  if ! aws application-autoscaling register-scalable-target \
    --service-namespace ecs \
    --resource-id "service/$CLUSTER/$SERVICE" \
    --scalable-dimension ecs:service:DesiredCount \
    --min-capacity 0 --max-capacity "$maximum" \
    --suspended-state "$demo_suspended" --region "$REGION" >/dev/null; then
    release_lock
    restore_service || true
    echo "Could not suspend frontend autoscaling." >&2
    return 1
  fi
  if ! aws ecs update-service --cluster "$CLUSTER" --service "$SERVICE" \
    --desired-count 0 --region "$REGION" >/dev/null; then
    release_lock
    restore_service || true
    echo "Could not stop frontend tasks." >&2
    return 1
  fi
  release_lock

  trap on_interrupt INT TERM
  echo "Waiting for frontend tasks to stop..."
  if ! aws ecs wait services-stable --cluster "$CLUSTER" --services "$SERVICE" --region "$REGION"; then
    echo "Frontend did not reach the expected stopped state. Restoring now." >&2
    restore_service || true
    return 1
  fi
  if [[ ! -s "$STATE_FILE" ]]; then
    echo "Frontend was manually restored during the wait; no demo timer started."
    return 0
  fi

  echo "Nginx/frontend is DOWN. Zabbix probes every minute; CloudWatch evaluates two 1-minute periods."
  echo "Automatic recovery in $duration seconds. Open Grafana in another tab to observe the incident."
  sleep "$duration"
  restore_service
  trap - INT TERM
}

show_status() {
  preflight
  local result
  result="$(aws ecs describe-services --cluster "$CLUSTER" --services "$SERVICE" --region "$REGION" --output json)"
  jq '.services[0] | {serviceName,status,desiredCount,runningCount,pendingCount,deployments}' <<<"$result"
  if [[ -s "$STATE_FILE" ]]; then
    echo "Active demo recovery snapshot:"
    jq '{started_at_utc,desired_count,min_capacity,max_capacity}' "$STATE_FILE"
  else
    echo "No active demo snapshot."
  fi
}

subscribe_email() {
  local email="$1" topic suffix existing
  [[ "$email" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || {
    echo "Invalid email address." >&2; return 2;
  }
  preflight
  suffix=":${PROJECT}-${ENVIRONMENT}-frontend-alerts"
  topic="$(aws sns list-topics --region "$REGION" --output json |
    jq -r --arg suffix "$suffix" '[.Topics[]?.TopicArn | select(endswith($suffix))] | if length == 1 then .[0] else empty end')"
  [[ -n "$topic" ]] || {
    echo "Frontend alert topic not found. Deploy the Terraform alert resources first." >&2
    return 1
  }
  existing="$(aws sns list-subscriptions-by-topic --topic-arn "$topic" --region "$REGION" --output json |
    jq -r --arg email "$email" '.Subscriptions[]? | select(.Endpoint == $email) | .SubscriptionArn' | head -n1)"
  if [[ -n "$existing" && "$existing" != "PendingConfirmation" ]]; then
    echo "Email subscription is already confirmed for $email."
    return 0
  fi
  if [[ "$existing" == "PendingConfirmation" ]]; then
    echo "Subscription is pending. Open the confirmation email sent to $email."
    return 0
  fi
  aws sns subscribe --topic-arn "$topic" --protocol email \
    --notification-endpoint "$email" --region "$REGION" >/dev/null
  echo "Confirmation email requested for $email. Click its Confirm subscription link to activate alerts."
}

usage() {
  cat <<'EOF'
NOVA Nginx demonstration controller:
  bash scripts/nginx-demo.sh down [--for 3m]   Stop only ECS frontend and auto-restore (default 3m)
  bash scripts/nginx-demo.sh up                Restore the exact saved task count and autoscaling settings
  bash scripts/nginx-demo.sh status            Show frontend state and any active recovery snapshot
  bash scripts/nginx-demo.sh subscribe-email EMAIL
                                                Subscribe email to down/recovery alerts (confirm via inbox)

Limits: 1 second to 15 minutes. Only the configured AWS account/region is accepted.
EOF
}

main() {
  local action="${1:-help}"
  shift || true
  case "$action" in
    down)
      local duration="3m"
      if (($#)); then
        [[ "$#" -eq 2 && "$1" == "--for" ]] || { usage >&2; exit 2; }
        duration="$2"
      fi
      start_demo "$duration"
      ;;
    up)
      (($# == 0)) || { usage >&2; exit 2; }
      preflight
      restore_service
      ;;
    status)
      (($# == 0)) || { usage >&2; exit 2; }
      show_status
      ;;
    subscribe-email)
      (($# == 1)) || { usage >&2; exit 2; }
      subscribe_email "$1"
      ;;
    help|-h|--help) usage ;;
    *) usage >&2; exit 2 ;;
  esac
}

main "$@"
