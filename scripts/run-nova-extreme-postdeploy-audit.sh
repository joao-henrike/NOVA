#!/usr/bin/env bash
# Download and run the NOVA post-deploy audit from the main branch.
# Read-only audit; the downloaded script itself enforces the AWS account scope.
set -Eeuo pipefail
ROOT_DIR="$(git rev-parse --show-toplevel 2>/dev/null || true)"
[[ -n "$ROOT_DIR" && -d "$ROOT_DIR/.git" ]] || {
  echo "ERRO: execute este launcher de dentro do repositório NOVA." >&2
  exit 2
}
DEPLOY_DIR="$ROOT_DIR/.deploy"
CONFIG_ENV="\${NOVA_CONFIG_ENV:-$DEPLOY_DIR/account-673664533002.env}"
[[ -f "$CONFIG_ENV" ]] || {
  echo "ERRO: configuração de conta ausente: $CONFIG_ENV" >&2
  exit 2
}
mkdir -p "$DEPLOY_DIR"
chmod 700 "$DEPLOY_DIR"
TMP_GZ="$(mktemp "$DEPLOY_DIR/nova-extreme-audit.XXXXXX.gz")"
TMP_SH="\${TMP_GZ%.gz}.sh"
cleanup() { rm -f -- "$TMP_GZ" "$TMP_SH"; }
trap cleanup EXIT

URL="https://raw.githubusercontent.com/joao-henrike/NOVA/main/scripts/nova-extreme-postdeploy-audit.sh.gz"
echo "Baixando NOVA Extreme Post-Deploy Audit da branch main..."
curl --fail --silent --show-error --location --retry 3 "$URL" --output "$TMP_GZ"
gzip -t "$TMP_GZ"
gzip -dc "$TMP_GZ" > "$TMP_SH"
chmod 700 "$TMP_SH"

export NOVA_ROOT="$ROOT_DIR"
export NOVA_CONFIG_ENV="$CONFIG_ENV"
"$TMP_SH" "$@"