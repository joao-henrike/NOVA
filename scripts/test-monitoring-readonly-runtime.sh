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
stage=compose-config
cleanup() {
  rc=$?
  trap - EXIT
  if (( rc != 0 )); then
    # Do not print environment, credentials or raw logs. State/exit codes only.
    printf 'Candidate failure stage: %s (exit %s)\n' "$stage" "$rc" >&2
    "${dc[@]}" ps --all || true
    for component in zabbix-server zabbix-web grafana; do
      cid="$("${dc[@]}" ps --all --quiet "$component" 2>/dev/null)" || continue
      [[ -n "$cid" ]] || continue
      docker inspect --format '{{.Name}} readonly={{.HostConfig.ReadonlyRootfs}} status={{.State.Status}} exit={{.State.ExitCode}} restarts={{.RestartCount}}' "$cid" || true
      # Only fixed categories, not raw log lines or credentials.
      docker logs --tail 100 "$cid" 2>&1 | awk '
        {line=tolower($0)}
        line ~ /read-only file system/ {ro++}
        line ~ /permission denied/ {perm++}
        line ~ /connection refused/ {conn++}
        line ~ /migration failed/ {migration++}
        END {printf "readonly_errors=%d permission_errors=%d connection_errors=%d migration_errors=%d\n",ro,perm,conn,migration}
      ' || true
    done
  fi
  "${dc[@]}" down --volumes --remove-orphans || rc=1
  exit "$rc"
}
trap cleanup EXIT
"${dc[@]}" config --quiet
stage=compose-start
"${dc[@]}" up -d --build zabbix-db zabbix-server zabbix-web grafana
wait_for() {
  stage="$1"; shift
  local attempt
  for ((attempt=1; attempt<=60; attempt++)); do
    if "$@" >/dev/null 2>&1; then
      printf 'PASS: %s (attempt %d)\n' "$stage" "$attempt"
      return 0
    fi
    sleep 4
  done
  printf 'FAIL: %s timed out\n' "$stage" >&2
  return 1
}
grafana_health() {
  curl --fail --silent --max-time 5 http://127.0.0.1:3000/api/health | jq -e '.database == "ok"' >/dev/null
}
zabbix_api() {
  curl --fail --silent --max-time 5 -H 'Content-Type: application/json-rpc' \
    --data '{"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}' \
    http://127.0.0.1:8081/api_jsonrpc.php | jq -e '.result | type=="string" and startswith("7.4.")' >/dev/null
}
zabbix_schema() {
  "${dc[@]}" exec -T zabbix-db psql -U zabbix -d zabbix -Atqc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" | tr -d '\r' | grep -Eq '^[1-9][0-9]+$'
}
plugin_ready() {
  "${dc[@]}" exec -T grafana sh -ec 'test -f /var/lib/grafana/plugins/alexanderzobnin-zabbix-app/plugin.json'
}
wait_for grafana-database grafana_health
wait_for zabbix-api zabbix_api
wait_for zabbix-schema zabbix_schema
wait_for grafana-plugin plugin_ready
# Final checks are separate, labeled and fail closed.
stage=readonly-state
for service in zabbix-server zabbix-web grafana; do
  stage="readonly-state-$service"
  cid="$("${dc[@]}" ps -q "$service")"
  [[ -n "$cid" ]]
  docker inspect --format '{{.HostConfig.ReadonlyRootfs}} {{.State.Running}} {{.RestartCount}}' "$cid" | grep -qx 'true true 0'
  docker inspect --format '{{.Name}} {{.Image}}' "$cid"
  image_id="$(docker inspect --format '{{.Image}}' "$cid")"
  docker image inspect --format '{{json .Config.Volumes}}' "$image_id" | python3 scripts/check-monitoring-volume-contract.py "$service"
  docker inspect --format '{{json .Mounts}}' "$cid" | python3 scripts/check-monitoring-volume-contract.py "$service" --mounts
done
stage=final-health
grafana_health
zabbix_api
zabbix_schema
plugin_ready
echo "Candidate read-only root runtime checks passed (Docker only; Fargate not verified)"
