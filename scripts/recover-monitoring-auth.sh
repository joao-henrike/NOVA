#!/usr/bin/env bash
# Legacy mutation modes retired: never reset administrator passwords or rewrite a secret.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
case "${1:-}" in
  status)
    [[ $# == 1 ]] || exit 2
    exec python3 "$ROOT/scripts/monitoring-recovery-status.py"
    ;;
  *)
    echo "Legacy auto/deploy/reset-admin disabled. Use status and the reviewed INF-31 runbook; no AWS mutation." >&2
    exit 2
    ;;
esac
