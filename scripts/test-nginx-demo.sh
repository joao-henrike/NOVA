#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/repo/scripts" "$TMP/repo/config" "$TMP/repo/.deploy" "$TMP/bin"
cp "$ROOT_DIR/scripts/nginx-demo.sh" "$TMP/repo/scripts/nginx-demo.sh"
cat > "$TMP/repo/config/dev.tfvars" <<'TFVARS'
project_name = "cloudstart"
environment  = "dev"
TFVARS
cat > "$TMP/repo/config/dev.env" <<'ENV'
AWS_REGION=us-east-1
EXPECTED_AWS_ACCOUNT_ID=673664533002
ENV

printf '2\n' > "$TMP/count"
cat > "$TMP/scaling.json" <<'JSON'
{"MinCapacity":2,"MaxCapacity":6,"SuspendedState":{"DynamicScalingInSuspended":false,"DynamicScalingOutSuspended":false,"ScheduledScalingSuspended":false}}
JSON
: > "$TMP/aws.calls"

cat > "$TMP/bin/aws" <<'MOCK'
#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\n' "$*" >> "$MOCK_CALLS"
case "$1 $2" in
  "sts get-caller-identity")
    printf '%s\n' "${MOCK_ACCOUNT:-673664533002}"
    ;;
  "ecs describe-services")
    count="$(cat "$MOCK_COUNT")"
    jq -n --argjson count "$count" '{
      failures:[],
      services:[{
        serviceName:"cloudstart-dev-frontend",status:"ACTIVE",
        desiredCount:$count,runningCount:$count,pendingCount:0,
        loadBalancers:[{targetGroupArn:"arn:aws:elasticloadbalancing:us-east-1:673664533002:targetgroup/frontend/abc"}],
        deployments:[]
      }]
    }'
    ;;
  "ecs update-service")
    shift 2
    while (($#)); do
      case "$1" in
        --desired-count) printf '%s\n' "$2" > "$MOCK_COUNT"; shift 2 ;;
        *) shift ;;
      esac
    done
    printf '{}\n'
    ;;
  "ecs wait")
    exit 0
    ;;
  "application-autoscaling describe-scalable-targets")
    jq -n --slurpfile s "$MOCK_SCALING" '{ScalableTargets:[$s[0]]}'
    ;;
  "application-autoscaling register-scalable-target")
    shift 2
    minimum="" maximum="" suspended=""
    while (($#)); do
      case "$1" in
        --min-capacity) minimum="$2"; shift 2 ;;
        --max-capacity) maximum="$2"; shift 2 ;;
        --suspended-state) suspended="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    jq -n --argjson min "$minimum" --argjson max "$maximum" --argjson suspended "$suspended" \
      '{MinCapacity:$min,MaxCapacity:$max,SuspendedState:$suspended}' > "$MOCK_SCALING"
    printf '{}\n'
    ;;
  "sns list-topics")
    jq -n '{Topics:[{TopicArn:"arn:aws:sns:us-east-1:673664533002:cloudstart-dev-frontend-alerts"}]}'
    ;;
  "sns list-subscriptions-by-topic")
    jq -n '{Subscriptions:[]}'
    ;;
  "sns subscribe")
    printf 'sns subscribe requested\n' >> "$MOCK_CALLS"
    printf '{}\n'
    ;;
  *)
    echo "Unexpected AWS command: $*" >&2
    exit 90
    ;;
esac
MOCK
chmod +x "$TMP/bin/aws"

export PATH="$TMP/bin:$PATH"
export MOCK_COUNT="$TMP/count"
export MOCK_SCALING="$TMP/scaling.json"
export MOCK_CALLS="$TMP/aws.calls"
export NOVA_CONFIG_ENV="$TMP/repo/config/dev.env"

bash "$TMP/repo/scripts/nginx-demo.sh" down --for 1s
[[ "$(cat "$MOCK_COUNT")" == "2" ]]
jq -e '.MinCapacity == 2 and .MaxCapacity == 6 and
  .SuspendedState.DynamicScalingInSuspended == false and
  .SuspendedState.DynamicScalingOutSuspended == false and
  .SuspendedState.ScheduledScalingSuspended == false' "$MOCK_SCALING" >/dev/null
[[ ! -e "$TMP/repo/.deploy/nginx-demo-state.json" ]]
grep -q -- '--desired-count 0' "$MOCK_CALLS"
grep -q -- '--desired-count 2' "$MOCK_CALLS"
echo "PASS: frontend outage is automatically restored with original autoscaling settings"

: > "$MOCK_CALLS"
bash "$TMP/repo/scripts/nginx-demo.sh" subscribe-email demo@example.com
grep -q 'sns subscribe requested' "$MOCK_CALLS"
echo "PASS: SNS email subscription command"

: > "$MOCK_CALLS"
if MOCK_ACCOUNT=999999999999 bash "$TMP/repo/scripts/nginx-demo.sh" status >/dev/null 2>&1; then
  echo "Wrong AWS account was accepted." >&2
  exit 1
fi
if grep -q 'ecs update-service\|register-scalable-target' "$MOCK_CALLS"; then
  echo "AWS mutation happened after account mismatch." >&2
  exit 1
fi
echo "PASS: wrong AWS account rejected before mutation"

if bash "$TMP/repo/scripts/nginx-demo.sh" down --for 16m >/dev/null 2>&1; then
  echo "Duration above 15 minutes was accepted." >&2
  exit 1
fi
echo "PASS: demo duration is bounded"
