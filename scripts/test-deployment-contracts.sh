#!/usr/bin/env bash
# Purely local, mock-plan tests. No AWS changes.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
guard="$ROOT/scripts/check-application-plan.sh"
make_plan() {
  jq -nc --arg addr "$1" --argjson acts "$2" \
    '{resource_changes:[{mode:"managed",address:$addr,change:{actions:$acts}}]}' > "$tmp/plan.json"
}
pass() { bash "$guard" "$tmp/plan.json" >/dev/null || { echo "Should allow: $1"; exit 1; }; }
fail() { if bash "$guard" "$tmp/plan.json" >/dev/null 2>&1; then echo "Should reject: $1" >&2; exit 1; fi; }
make_plan aws_ecs_task_definition.backend '["delete","create"]'; pass "backend task revision"
make_plan aws_vpc_security_group_egress_rule.frontend_ecr_https '["create"]'; pass "frontend ECR HTTPS outbound rule"
make_plan aws_vpc_security_group_egress_rule.frontend_ecr_https '["delete"]'; fail "frontend ECR HTTPS deletion"
make_plan aws_vpc_security_group_egress_rule.frontend_unrestricted '["create"]'; fail "unreviewed frontend outbound rule"

make_plan aws_ecs_task_definition.monitoring '["create","delete"]'; pass "monitoring revision"
make_plan aws_iam_role_policy.ecs_finops_readonly '["create"]'; pass "FinOps read-only task role policy"
make_plan aws_iam_role_policy.ecs_finops_readonly '["delete"]'; fail "FinOps permission policy deletion"
make_plan aws_cloudwatch_log_group.finops '["create"]'; pass "FinOps collector log group"
make_plan aws_cloudwatch_log_group.finops '["delete"]'; fail "FinOps collector log group deletion"
make_plan aws_ecs_service.backend '["update"]'; pass "service update"
make_plan aws_ecs_service.backend '["delete"]'; fail "service deletion"
# New incident resources require complete exact attributes, never address alone.
make_plan 'aws_cloudwatch_log_metric_filter.monitoring_signals["cycle"]' '["create"]'; fail "unverified metric filter"
make_plan aws_cloudwatch_metric_alarm.collector_heartbeat_missing '["create"]'; fail "unverified alarm"
jq -nc '{resource_changes:[{mode:"managed",address:"aws_lb_target_group.grafana[0]",change:{actions:["update"],before:{name:"cloudstart-dev-grafana-tg",port:3000,load_balancing_cross_zone_enabled:"use_load_balancer_configuration"},after:{name:"cloudstart-dev-grafana-tg",port:3000,load_balancing_cross_zone_enabled:"true"},after_unknown:{}}}]}' > "$tmp/plan.json"
pass "Grafana cross-zone only"
jq '.resource_changes[0].change.after.port=80' "$tmp/plan.json" > "$tmp/mutated.json"
mv "$tmp/mutated.json" "$tmp/plan.json"
fail "Grafana target port change"
jq -nc '{resource_changes:[{mode:"managed",address:"aws_cloudwatch_metric_alarm.collector_heartbeat_missing",change:{actions:["create"],before:null,after:{alarm_name:"cloudstart-dev-collector-heartbeat-missing",namespace:"NOVA/cloudstart-dev/Monitoring",metric_name:"CollectorCycle",statistic:"Sum",period:900,evaluation_periods:2,datapoints_to_alarm:2,threshold:1,comparison_operator:"LessThanThreshold",treat_missing_data:"breaching",alarm_actions:[],ok_actions:[]},after_unknown:{}}}]}' > "$tmp/plan.json"
pass "reviewed heartbeat alarm"
jq '.resource_changes[0].change.after.alarm_actions=["arn:aws:sns:us-east-1:123456789012:unreviewed"]' "$tmp/plan.json" > "$tmp/mutated.json"
mv "$tmp/mutated.json" "$tmp/plan.json"
fail "unreviewed alarm delivery"
jq -nc '{resource_changes:[{mode:"managed",address:"aws_cloudwatch_log_metric_filter.monitoring_signals[\"cycle\"]",change:{actions:["create"],before:null,after:{name:"cloudstart-dev-cycle",log_group_name:"/ecs/cloudstart-dev/monitoring",pattern:"{ $.event = \"nova_monitoring_cycle\" }",metric_transformation:[{name:"CollectorCycle",namespace:"NOVA/cloudstart-dev/Monitoring",value:"1"}]},after_unknown:{}}}]}' > "$tmp/plan.json"
pass "reviewed collector filter"
jq '.resource_changes[0].change.after.log_group_name="/other"' "$tmp/plan.json" > "$tmp/mutated.json"
mv "$tmp/mutated.json" "$tmp/plan.json"
fail "unreviewed log group"
make_plan aws_budgets_budget.finops_monthly '["create"]'; fail "budget requires separate review"
make_plan aws_db_instance.this '["update"]'; fail "RDS modification"
make_plan aws_s3_object.finops_worker '["create"]'; pass "FinOps worker asset create"
make_plan aws_s3_object.finops_worker '["update"]'; pass "FinOps worker asset update"
make_plan aws_s3_object.finops_worker '["delete"]'; fail "FinOps worker asset deletion"
make_plan aws_s3_object.finops_renderer '["create"]'; pass "FinOps renderer asset create"
make_plan aws_s3_object.finops_renderer '["update"]'; pass "FinOps renderer asset update"
make_plan aws_s3_object.finops_renderer '["delete"]'; fail "FinOps renderer asset deletion"
make_plan aws_s3_bucket.monitoring_assets '["create"]'; pass "monitoring asset bucket"
make_plan aws_s3_bucket.monitoring_assets '["delete"]'; fail "monitoring bucket deletion"
make_plan aws_kms_key.monitoring_task_events '["create"]'; pass "monitoring KMS"
make_plan aws_kms_key.monitoring_task_events '["delete"]'; fail "monitoring KMS deletion"
# Frontend SNS delivery: create-only resources and one exact KMS statement.
for resource in aws_sns_topic.frontend_alerts aws_sns_topic_policy.frontend_alerts 'aws_cloudwatch_metric_alarm.frontend_no_healthy_targets[0]'; do
  make_plan "$resource" '["create"]'; pass "frontend alert create"
  make_plan "$resource" '["delete"]'; fail "frontend alert delete"
  make_plan "$resource" '["update"]'; fail "unreviewed frontend alert update"
done
python3 - "$tmp/plan.json" <<'PY'
import json
import sys
account = "123456789012"
old = {"Version": "2012-10-17", "Statement": [{"Sid": "EnableAccountIAM", "Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::" + account + ":root"}, "Action": "kms:*", "Resource": "*"}]}
new = {**old, "Statement": old["Statement"] + [{
    "Sid": "AllowCloudWatchAlarmsForFrontendSNS", "Effect": "Allow",
    "Principal": {"Service": "cloudwatch.amazonaws.com"},
    "Action": ["kms:Decrypt", "kms:GenerateDataKey*"], "Resource": "*",
    "Condition": {"StringEquals": {"aws:SourceAccount": account},
                  "ArnLike": {"aws:SourceArn": "arn:aws:cloudwatch:us-east-1:" + account + ":alarm:cloudstart-dev-frontend-no-healthy-targets"}}
}]}
base = {"arn": "arn:aws:kms:us-east-1:" + account + ":key/test-key", "enable_key_rotation": True}
with open(sys.argv[1], "w") as f:
    json.dump({"resource_changes": [{"mode": "managed", "address": "aws_kms_key.monitoring_task_events",
          "change": {"actions": ["update"], "before": {**base, "policy": json.dumps(old)},
                     "after": {**base, "policy": json.dumps(new)}, "after_unknown": {}}}]}, f)
PY
pass "scoped KMS policy addition"
cp "$tmp/plan.json" "$tmp/kms-good.json"
jq '.resource_changes[0].change.after.enable_key_rotation=false' "$tmp/kms-good.json" > "$tmp/plan.json"
fail "KMS rotation setting change"
jq '.resource_changes[0].change.after.policy |= (fromjson | .Statement[1].Action=["kms:*"] | tojson)' "$tmp/kms-good.json" > "$tmp/plan.json"
fail "KMS excessive permissions"
jq '.resource_changes[0].change.after.policy |= (fromjson | .Statement[0].Effect="Deny" | tojson)' "$tmp/kms-good.json" > "$tmp/plan.json"
fail "KMS existing policy change"
jq '.resource_changes[0].change.after.policy |= (fromjson | .Statement[1].Condition.ArnLike["aws:SourceArn"]="*" | tojson)' "$tmp/kms-good.json" > "$tmp/plan.json"
fail "KMS unscoped alarm"

make_plan aws_db_instance.monitoring '["delete","create"]'; fail "monitoring DB replacement"
make_plan aws_db_instance.monitoring '["update"]'; fail "unverified monitoring DB update"
jq -nc '{resource_changes:[{mode:"managed",address:"aws_db_instance.monitoring",change:{actions:["update"],before:{backup_retention_period:1,instance_class:"db.t4g.micro"},after:{backup_retention_period:7,instance_class:"db.t4g.micro"},after_unknown:{}}}]}' > "$tmp/plan.json"
pass "monitoring backup retention only"
jq '.resource_changes[0].change.after.instance_class="db.t4g.large"' "$tmp/plan.json" > "$tmp/mutated.json"
mv "$tmp/mutated.json" "$tmp/plan.json"
fail "monitoring RDS instance change mixed with retention"
jq -nc '{resource_changes:[{mode:"managed",address:"aws_secretsmanager_secret_version.grafana_admin",change:{actions:["delete","create"],before:{secret_id:"same"},after:{secret_id:"same"}}}]}' > "$tmp/plan.json"
pass "Grafana secret version replacement"
jq '.resource_changes[0].change.after.secret_id="different"' "$tmp/plan.json" > "$tmp/mutated.json"
mv "$tmp/mutated.json" "$tmp/plan.json"
fail "different Grafana secret"

make_plan aws_ecs_task_definition.backend '["delete"]'; fail "task deletion"
make_plan aws_iam_role.unknown '["create"]'; fail "unexpected IAM"
printf '{}' > "$tmp/plan.json"; fail "bad plan JSON"
# Partial-state infrastructure baseline reconciliation: allow needed creates,
# the one known ingress update and three retired egress rules only.
baseline_guard="$ROOT/scripts/check-baseline-plan.sh"
baseline_pass() { bash "$baseline_guard" "$tmp/plan.json" >/dev/null || { echo "Baseline should allow: $1" >&2; exit 1; }; }
baseline_fail() { if bash "$baseline_guard" "$tmp/plan.json" >/dev/null 2>&1; then echo "Baseline should reject: $1" >&2; exit 1; fi; }
make_plan aws_db_instance.this '["create"]'; baseline_pass "missing RDS create"
make_plan aws_ecs_cluster.this '["create"]'; baseline_pass "missing ECS cluster create"
make_plan aws_iam_role.ecs_execution '["create"]'; baseline_pass "missing IAM role create"
make_plan 'aws_vpc_security_group_ingress_rule.alb_http[0]' '["update"]'; baseline_pass "legacy ALB ingress description"
for obsolete in frontend_https monitoring_db_all rds_all; do
  make_plan "aws_vpc_security_group_egress_rule.$obsolete" '["delete"]'
  baseline_pass "retire known obsolete security rule $obsolete"
done
make_plan aws_db_instance.this '["delete"]'; baseline_fail "RDS deletion"
make_plan aws_db_instance.this '["delete","create"]'; baseline_fail "RDS replacement"
make_plan 'aws_lb.this[0]' '["delete"]'; baseline_fail "ALB deletion"
make_plan aws_vpc.this '["update"]'; baseline_fail "unreviewed VPC update"
make_plan aws_vpc_security_group_egress_rule.alb_to_frontend '["delete"]'; baseline_fail "unexpected security rule deletion"
make_plan aws_ecs_service.frontend '["update"]'; baseline_fail "existing application service update"

# Imported IAM and Grafana may be normalized, but only exact safe fields.
make_import_update() {
  jq -nc --arg addr "$1" --argjson before "$2" --argjson after "$3" \
    '{resource_changes:[{mode:"managed",address:$addr,change:{actions:["update"],before:$before,after:$after,after_unknown:{}}}]}' \
    > "$tmp/plan.json"
}
for role in ecs_backend_task ecs_execution ecs_frontend_task ecs_monitoring_execution ecs_monitoring_task; do
  make_import_update "aws_iam_role.$role" \
    '{"id":"same","name":"unchanged","tags":{}}' \
    '{"id":"same","name":"unchanged","tags":{"Owner":"cloudstart"}}'
  baseline_pass "imported IAM tags $role"
done
ecs_trust="$(jq -nc '{Version:"2012-10-17",Statement:[{Effect:"Allow",Action:"sts:AssumeRole",Principal:{Service:"ecs-tasks.amazonaws.com"}}]}')"
jq -nc --arg trust "$ecs_trust" \
  '{resource_changes:[{mode:"managed",address:"aws_iam_role.ecs_execution",change:{actions:["update"],before:{id:"same",assume_role_policy:"{}"},after:{id:"same",assume_role_policy:$trust}}}]}' > "$tmp/plan.json"
baseline_pass "imported IAM ECS-only trust"
make_import_update aws_secretsmanager_secret.grafana_admin \
  '{"id":"same","name":"unchanged","tags":{},"recovery_window_in_days":7}' \
  '{"id":"same","name":"unchanged","tags":{"Owner":"cloudstart"},"recovery_window_in_days":0}'
baseline_pass "imported Grafana secret metadata"

make_import_update aws_secretsmanager_secret.grafana_admin \
  '{"id":"same","name":"unchanged","force_overwrite_replica_secret":null}' \
  '{"id":"same","name":"unchanged","force_overwrite_replica_secret":false}'
baseline_pass "Grafana imported secret has replica overwrite disabled"
make_import_update aws_secretsmanager_secret.grafana_admin \
  '{"id":"same","name":"unchanged","force_overwrite_replica_secret":false}' \
  '{"id":"same","name":"unchanged","force_overwrite_replica_secret":true}'
baseline_fail "Grafana replica overwrite enabled"
make_import_update aws_secretsmanager_secret.grafana_admin \
  '{"id":"same","name":"unchanged","force_overwrite_replica_secret":false}' \
  '{"id":"same","name":"unchanged","force_overwrite_replica_secret":null}'
baseline_fail "Grafana replica overwrite should not return to undefined"

make_import_update aws_iam_role.ecs_execution \
  '{"id":"same","name":"unchanged"}' '{"id":"same","name":"renamed"}'
baseline_fail "IAM role rename"
make_import_update aws_iam_role.ecs_execution \
  '{"id":"same","assume_role_policy":"{}"}' \
  '{"id":"same","assume_role_policy":"{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"sts:AssumeRole\",\"Principal\":{\"AWS\":\"*\"}}]}"}'
baseline_fail "IAM broad trust"
make_import_update aws_secretsmanager_secret.grafana_admin \
  '{"id":"same","kms_key_id":"key-a"}' '{"id":"same","kms_key_id":"key-b"}'
baseline_fail "Grafana KMS change"
make_import_update aws_secretsmanager_secret.grafana_admin \
  '{"id":"same","recovery_window_in_days":7}' '{"id":"same","recovery_window_in_days":30}'
baseline_fail "Grafana unreviewed recovery window"
make_plan aws_iam_role.ecs_execution '["delete","create"]'
baseline_fail "IAM replacement"

printf '{}' > "$tmp/plan.json"; baseline_fail "invalid baseline plan"
jq -nc '{resource_changes:[
  {mode:"managed",address:"aws_db_instance.this",change:{actions:["create"]}},
  {mode:"managed",address:"aws_vpc.this",change:{actions:["delete"]}}
]}' > "$tmp/plan.json"
baseline_fail "mixed plan with unsafe deletion"

# Prevent the bootstrap IAM policy from generating duplicate SIDs when both
# runtime and migrator secret ARNs are configured. No AWS access is needed.
python3 - "$ROOT/iam.tf" <<'PY'
from pathlib import Path
import re
import sys

source = Path(sys.argv[1]).read_text(encoding="utf-8")
begin = 'data "aws_iam_policy_document" "ecs_db_bootstrap_execution_permissions" {'
end = 'resource "aws_iam_role" "ecs_db_bootstrap_execution" {'
assert source.count(begin) == 1 and source.count(end) == 1
block = source.split(begin, 1)[1].split(end, 1)[0]
assert len(re.findall(r'\bsid\s*=\s*"ReadApplicationDatabaseRoleSecrets"', block)) == 1
assert 'for_each = length(compact([' in block
assert '])) > 0 ? [1] : []' in block
assert re.search(r'resources\s*=\s*compact\(\[\s*var\.db_runtime_secret_arn,\s*var\.db_migrator_secret_arn,?\s*\]\)', block)
assert 'resources = [statement.value]' not in block
sids = re.findall(r'\bsid\s*=\s*"([^"]+)"', block)
assert len(sids) == len(set(sids)), f"Duplicate bootstrap IAM SIDs: {sids}"
print("Bootstrap IAM policy SID contract passed.")
PY

# Only outbound HTTPS is granted to frontend tasks for private ECR pulls.
python3 - "$ROOT/security_groups.tf" <<'PY'
from pathlib import Path
import re
import sys

source = Path(sys.argv[1]).read_text(encoding="utf-8")
start = 'resource "aws_vpc_security_group_egress_rule" "frontend_ecr_https" {'
assert source.count(start) == 1
rule = source.split(start, 1)[1].split("\n}", 1)[0]
for field, value in (
    ("security_group_id", "aws_security_group.frontend.id"),
    ("cidr_ipv4", '"0.0.0.0/0"'),
    ("from_port", "443"),
    ("to_port", "443"),
    ("ip_protocol", '"tcp"'),
):
    assert re.search(rf"^\s*{field}\s*=\s*{re.escape(value)}\s*$", rule, re.MULTILINE), field
print("Frontend ECR egress contract passed.")
PY

# Reconciliation must refresh AWS to detect state drift, not trust a nonempty state.
grep -q -- '-refresh=true' "$ROOT/scripts/deploy.sh"
grep -q 'reconcile_baseline' "$ROOT/scripts/deploy.sh"
grep -q "aws_ecs_service" "$ROOT/scripts/deploy.sh"

for script in deploy.sh doctor.sh destroy-all.sh snapshot-rds-before-destroy.sh delete-project-secrets.sh check-baseline-plan.sh; do
  bash -n "$ROOT/scripts/$script"
done
bash -n "$ROOT/scripts/bootstrap-local.sh"
# Bootstrap must retry transient release-download failures and verify the pinned TFLint asset.
grep -Fq -- '--retry-all-errors' "$ROOT/scripts/bootstrap-local.sh"
grep -Fq -- 'sha256sum --check --status' "$ROOT/scripts/bootstrap-local.sh"
# The teardown parent sources dev.env as plain shell variables; fail closed if
# it forgets to export them to the snapshot and secret-deletion subprocesses.
python3 - "$ROOT/scripts/destroy-all.sh" <<'PY'
from pathlib import Path
import sys

source = Path(sys.argv[1]).read_text(encoding="utf-8")
assert 'source "$CONFIG_ENV"' in source
export = 'export EXPECTED_AWS_ACCOUNT_ID TF_STATE_BUCKET TF_STATE_KEY LEGACY_TF_STATE_KEYS'
assert export in source
assert source.index(export) > source.index('source "$CONFIG_ENV"')
assert source.index(export) < source.index('bash "$ROOT_DIR/scripts/snapshot-rds-before-destroy.sh"')
assert source.index(export) < source.index('bash "$ROOT_DIR/scripts/delete-project-secrets.sh"')
print("Teardown child-process environment contract passed.")
PY

# Check the fail-closed RDS snapshot helper without AWS credentials.
# Synthetic account, exact query responses, no network or real AWS fallback.
mkdir -p "$tmp/mock-bin"
cat > "$tmp/mock-bin/aws" <<'MOCK'
#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\n' "$*" >> "$MOCK_AWS_CALLS"
case "$*" in
  *"sts get-caller-identity"*) echo "${MOCK_ACCOUNT:-123456789012}" ;;
  *"rds describe-db-instances"*"cloudstart-dev-monitoring-db"*)
    echo "DBInstanceNotFound" >&2; exit 254 ;;
  *"rds describe-db-instances"*"cloudstart-dev-db"*"DbiResourceId"*)
    echo db-synthetic-source ;;
  *"rds describe-db-instances"*"cloudstart-dev-db"*"DBInstanceStatus"*) echo available ;;
  *"rds create-db-snapshot"*)
    if [[ "$MOCK_SNAPSHOT_CASE" == create-failure ]]; then
      echo "Simulated snapshot failure" >&2; exit 41
    fi ;;
  *"rds wait db-snapshot-available"*)
    if [[ "$MOCK_SNAPSHOT_CASE" == wait-failure ]]; then exit 42; fi ;;
  *"rds describe-db-snapshots"*)
    encrypted=true; source=db-synthetic-source; status=available
    case "$MOCK_SNAPSHOT_CASE" in
      unencrypted) encrypted=false ;;
      wrong-source) source=db-different-source ;;
      incomplete) status=creating ;;
    esac
    jq -nc --arg source "$source" --arg status "$status" --argjson encrypted "$encrypted" \
      '{Status:$status,DBInstanceIdentifier:"cloudstart-dev-db",DbiResourceId:$source,Encrypted:$encrypted,SnapshotType:"manual"}'
    ;;
  *) echo "Unexpected mock action" >&2; exit 90 ;;
esac
MOCK
chmod +x "$tmp/mock-bin/aws"
export AWS_REGION=us-east-1 EXPECTED_AWS_ACCOUNT_ID=123456789012
export MOCK_AWS_CALLS="$tmp/aws.calls" MOCK_ACCOUNT=123456789012 MOCK_SNAPSHOT_CASE=success
: > "$MOCK_AWS_CALLS"
snapshot_test() {
  PATH="$tmp/mock-bin:$PATH" bash "$ROOT/scripts/snapshot-rds-before-destroy.sh"
}
snapshot_test > "$tmp/snapshots.out"
grep -q '^PRESERVED_SNAPSHOT=cloudstart-dev-db-pre-destroy-[0-9]\{20\}$' "$tmp/snapshots.out"
grep -qx 'ABSENT_DATABASE=cloudstart-dev-monitoring-db' "$tmp/snapshots.out"
grep -q 'rds describe-db-snapshots' "$MOCK_AWS_CALLS"
echo "PASS: encrypted snapshot with verified source identity"
for scenario in create-failure wait-failure unencrypted wrong-source incomplete; do
  export MOCK_SNAPSHOT_CASE="$scenario"
  : > "$MOCK_AWS_CALLS"
  if snapshot_test > "$tmp/snapshots.out" 2> "$tmp/snapshots.err"; then
    echo "Snapshot scenario should fail: $scenario" >&2; exit 1
  fi
  if grep -q '^PRESERVED_SNAPSHOT=' "$tmp/snapshots.out"; then
    echo "Unverified snapshot reported as preserved" >&2; exit 1
  fi
  echo "PASS: rejected $scenario"
done
export MOCK_ACCOUNT=999999999999 MOCK_SNAPSHOT_CASE=success
: > "$MOCK_AWS_CALLS"
if snapshot_test > "$tmp/snapshots.out" 2> "$tmp/snapshots.err"; then
  echo "Wrong account should fail" >&2; exit 1
fi
if grep -q 'rds ' "$MOCK_AWS_CALLS"; then
  echo "RDS called before validating account" >&2; exit 1
fi
echo "PASS: rejected wrong account before RDS"
echo "Deploy and teardown contract tests passed."
