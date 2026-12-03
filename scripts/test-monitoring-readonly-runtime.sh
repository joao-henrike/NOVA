#!/usr/bin/env bash
# CI-only disposable Docker compatibility candidate, no AWS calls.
set -Eeuo pipefail
umask 077
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || {
  echo "This candidate test is restricted to disposable GitHub-hosted runners." >&2
  exit 2
}
cd "$(dirname "$0")/.."
project="nova-ro-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
[[ "$project" =~ ^nova-ro-[0-9]+-[0-9]+$ ]] || exit 2
dc=(docker compose -p "$project" -f docker-compose.monitoring.yml -f docker-compose.monitoring-hardening.yml)
cleanup() {
  rc=$?
  trap - EXIT
  if (( rc != 0 )); then
    # Do not print environment, credentials or raw logs. State/exit codes only.
    "${dc[@]}" ps --all || true
  fi
  "${dc[@]}" down --volumes --remove-orphans || rc=1
  exit "$rc"
}
trap cleanup EXIT
"${dc[@]}" config --quiet
"${dc[@]}" up -d zabbix-db zabbix-server zabbix-web grafana
for _ in $(seq 1 90); do
  if curl --fail --silent --max-time 3 http://127.0.0.1:8081/ >/dev/null &&
     curl --fail --silent --max-time 3 http://127.0.0.1:3000/api/health | jq -e '.database == "ok"' >/dev/null &&
     "${dc[@]}" exec -T zabbix-server sh -ec 'kill -0 1 && zabbix_server -V >/dev/null'; then
    break
  fi
  sleep 4
done
curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8081/ >/dev/null
curl --fail --silent --show-error --max-time 5 http://127.0.0.1:3000/api/health | jq -e '.database == "ok"' >/dev/null
curl --fail --silent --show-error --max-time 5 -H 'Content-Type: application/json-rpc' \
  --data '{"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}' \
  http://127.0.0.1:8081/api_jsonrpc.php | jq -e '.result | type=="string" and startswith("7.4.")' >/dev/null
for service in zabbix-server zabbix-web grafana; do
  cid="$("${dc[@]}" ps -q "$service")"
  [[ -n "$cid" ]]
  docker inspect --format '{{.HostConfig.ReadonlyRootfs}} {{.State.Running}} {{.RestartCount}}' "$cid" | grep -qx 'true true 0'
  docker inspect --format '{{.Name}} {{.Image}}' "$cid"
done
# Prove the plugin exists before accepting the candidate. No credentials printed.
plugin=false
for _ in $(seq 1 30); do
  if "${dc[@]}" exec -T grafana sh -ec 'test -f /var/lib/grafana/plugins/alexanderzobnin-zabbix-app/plugin.json'; then
    plugin=true
    break
  fi
  sleep 4
done
[[ "$plugin" == true ]]
# Fresh local database only; never connect to a real deployment.
"${dc[@]}" exec -T zabbix-db psql -U zabbix -d zabbix -Atqc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" | grep -Eq '^[1-9][0-9]+$'
echo "Candidate read-only root runtime checks passed (Docker only; Fargate not verified)"
