#!/usr/bin/env bash
# One-shot persistent collector for an authorized host. No service installation.
set -Eeuo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
: "${NOVA_FINOPS_DB:?Set account-scoped database on durable private storage}"
: "${NOVA_CONFIG_ENV:?Set reviewed account configuration}"
[[ "$NOVA_FINOPS_DB" == /* && "$NOVA_CONFIG_ENV" == /* ]] || exit 2
dir="$(dirname "$NOVA_FINOPS_DB")"
[[ -d "$dir" && ! -L "$dir" && "$(stat -c %a "$dir")" == 700 && -O "$dir" ]] || exit 2
exec 9>"$dir/collect.lock"
flock -n 9 || { echo "FinOps collection already running"; exit 2; }
exec python3 "$ROOT/finops/finops.py" --db "$NOVA_FINOPS_DB" collect --days 30
