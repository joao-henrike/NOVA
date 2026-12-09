#!/usr/bin/env bash
# Read-only public acceptance. Never bypass certificate validation.
set -euo pipefail
[[ $# == 2 ]] || { echo "Usage: $0 ALB_DNS APPROVED_DOMAIN" >&2; exit 2; }
alb="$1"; domain="$2"
[[ "$alb" =~ ^[A-Za-z0-9.-]+\.elb\.amazonaws\.com$ ]] || exit 2
[[ "$domain" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}$ ]] || exit 2
redirect="$(curl --silent --show-error --max-time 15 --output /dev/null --write-out '%{http_code} %{redirect_url}' "http://$alb/health?nova_tls=1")"
[[ "$redirect" == "301 https://$domain/health?nova_tls=1" ]] || { echo "Unexpected canonical redirect" >&2; exit 1; }
for route in / /health /api/health /api/info /api/health/db /grafana/api/health /api/items; do
  expected=200
  [[ "$route" != /api/items ]] || expected=401
  # Test the actual DNS route and direct ALB path with the same TLS SNI.
  for mode in public direct; do
    args=()
    [[ "$mode" != direct ]] || args+=(--connect-to "$domain:443:$alb:443")
    code="$(curl --silent --show-error --max-time 15 "${args[@]}" --output /dev/null --write-out '%{http_code}' "https://$domain$route")"
    [[ "$code" == "$expected" ]] || { echo "FAIL $mode $route: HTTP $code" >&2; exit 1; }
    echo "PASS $mode $route: HTTP $code"
  done
done
