#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT

mkdir -p "$TEMP_DIR/repo/scripts" "$TEMP_DIR/repo/config" "$TEMP_DIR/mock-bin"
cp "$ROOT_DIR/scripts/nova-ops.sh" "$TEMP_DIR/repo/scripts/nova-ops.sh"
cp "$ROOT_DIR/config/dev.tfvars" "$TEMP_DIR/repo/config/dev.tfvars"
cp "$ROOT_DIR/config/dev.env" "$TEMP_DIR/repo/config/dev.env"
unset NOVA_CONFIG_ENV NOVA_EXPECTED_ACCOUNT_ID NOVA_AWS_REGION
export NOVA_OPS_TEST_ACCOUNT="$(awk -F= '$1=="EXPECTED_AWS_ACCOUNT_ID" {print $2}' "$TEMP_DIR/repo/config/dev.env")"

cat > "$TEMP_DIR/mock-bin/aws" <<'MOCK_AWS'
#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\n' "$*" >> "$NOVA_OPS_TEST_LOG"
case "$*" in
  *"sts get-caller-identity"*) printf '%s\n' "$NOVA_OPS_TEST_ACCOUNT" ;;
  *"application-autoscaling register-scalable-target"*) printf '{}\n' ;;
  *"ecs update-service"*) printf '{}\n' ;;
  *"ecs describe-services"*) printf '0\n' ;;
  *"rds describe-db-instances"*) printf 'available\n' ;;
  *"rds stop-db-instance"*) printf '{}\n' ;;
  *) printf 'Unexpected mocked AWS command: %s\n' "$*" >&2; exit 90 ;;
esac
MOCK_AWS
chmod +x "$TEMP_DIR/mock-bin/aws"

# The full-infrastructure controller is syntax-checked and statically guarded without AWS access.
bash -n "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
for function in start_database_for_resume wait_for_database_available start_all_workloads shutdown resume; do
  grep -qx "$function() {" "$ROOT_DIR/scripts/nova-ops-infrastructure.sh" || {
    printf 'FAIL: missing lifecycle function %s\n' "$function" >&2; exit 1;
  }
done
for stage in shutdown resume-network resume-services; do
  grep -Fq "release_plan_gate.py\" $stage " "$ROOT_DIR/scripts/nova-ops-infrastructure.sh" || {
    printf 'FAIL: missing exact plan approval for %s\n' "$stage" >&2; exit 1;
  }
done
grep -Fq 'create_and_review_plan resume-network' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
grep -Fq 'create_and_review_plan resume-services' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
grep -q 'enable_nat_gateways=$nat' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
grep -q 'enable_public_alb=$alb' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
grep -q 'SHUTDOWN ' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
grep -q 'RESUME ' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
grep -q 'plan_scope_is_safe' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"
if grep -qE 'terraform[[:space:]]+destroy' "$ROOT_DIR/scripts/nova-ops-infrastructure.sh"; then
  printf 'FAIL: the NOVA Ops controller must not call terraform destroy.\\n' >&2
  exit 1
fi

export PATH="$TEMP_DIR/mock-bin:$PATH"
export NOVA_OPS_TEST_LOG="$TEMP_DIR/aws-calls.log"

bash "$TEMP_DIR/repo/scripts/nova-ops.sh" help >/dev/null
bash "$TEMP_DIR/repo/scripts/nova-ops.sh" scale frontend 1 >/dev/null
grep -q 'application-autoscaling register-scalable-target' "$NOVA_OPS_TEST_LOG"
grep -q -- '--min-capacity 1' "$NOVA_OPS_TEST_LOG"
grep -q 'ecs update-service' "$NOVA_OPS_TEST_LOG"
grep -q -- '--desired-count 1' "$NOVA_OPS_TEST_LOG"

if bash "$TEMP_DIR/repo/scripts/nova-ops.sh" scale frontend 7 >/dev/null 2>&1; then
  printf 'FAIL: scale exceeded the Terraform-configured maximum.\n' >&2
  exit 1
fi

if NOVA_EXPECTED_ACCOUNT_ID=999999999999 bash "$TEMP_DIR/repo/scripts/nova-ops.sh" scale frontend 1 >/dev/null 2>&1; then
  printf 'FAIL: wrong AWS account was accepted.\n' >&2
  exit 1
fi
if grep -q 'ecs update-service' "$NOVA_OPS_TEST_LOG" && [[ "$(grep -c 'ecs update-service' "$NOVA_OPS_TEST_LOG")" -ne 1 ]]; then
  printf 'FAIL: a service mutation was attempted after account mismatch.\n' >&2
  exit 1
fi

if bash "$TEMP_DIR/repo/scripts/nova-ops.sh" scale monitoring 2 >/dev/null 2>&1; then
  printf 'FAIL: monitoring accepted more than one replica.\n' >&2
  exit 1
fi

if bash "$TEMP_DIR/repo/scripts/nova-ops.sh" logs unknown >/dev/null 2>&1; then
  printf 'FAIL: an unknown log group was accepted.\n' >&2
  exit 1
fi

if bash "$TEMP_DIR/repo/scripts/nova-ops.sh" db stop application </dev/null >/dev/null 2>&1; then
  printf 'FAIL: RDS stop ran without an interactive exact confirmation.\n' >&2
  exit 1
fi
if grep -q 'rds stop-db-instance' "$NOVA_OPS_TEST_LOG"; then
  printf 'FAIL: RDS stop API was called without confirmation.\n' >&2
  exit 1
fi

printf 'NOVA Ops tests passed.\n'
