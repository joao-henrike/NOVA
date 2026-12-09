#!/bin/sh
# Fresh split databases only. Never reset credentials or migrate existing data.
set -eu
umask 077
export PSQL_HISTORY=/dev/null PGSSLMODE=verify-full PGCONNECT_TIMEOUT=10
export PGSSLROOTCERT=/tmp/nova-split-rds-ca.pem
trap 'rm -f "$PGSSLROOTCERT"' EXIT
: "${NOVA_RDS_CA_BUNDLE:?}" "${NOVA_RDS_CA_SHA256:?}" "${NOVA_GRAFANA_DB_PASSWORD:?}" "${NOVA_ZABBIX_DB_PASSWORD:?}"
test "${#NOVA_GRAFANA_DB_PASSWORD}" -ge 32
test "${#NOVA_ZABBIX_DB_PASSWORD}" -ge 32
test "$NOVA_GRAFANA_DB_PASSWORD" != "$NOVA_ZABBIX_DB_PASSWORD"
printf '%s' "$NOVA_RDS_CA_BUNDLE" > "$PGSSLROOTCERT"
test "$(sha256sum "$PGSSLROOTCERT" | cut -d ' ' -f 1)" = "$NOVA_RDS_CA_SHA256" || {
  echo "Split DB init: CA integrity check failed" >&2
  exit 1
}
# Avoid displaying SQL and database errors which could contain credentials.
# Review database statement logging before execution (see runbook).
if ! psql -X -q -v ON_ERROR_STOP=1 >/dev/null 2>&1 <<'SQL'
SELECT pg_advisory_lock(741602311);
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname IN ('nova_split_grafana','nova_split_zabbix'))
     OR EXISTS (SELECT 1 FROM pg_database WHERE datname IN ('nova_split_grafana','nova_split_zabbix'))
  THEN
    RAISE EXCEPTION 'Existing split resources require review; refusing mutation';
  END IF;
END $$;
\getenv grafana_password NOVA_GRAFANA_DB_PASSWORD
\getenv zabbix_password NOVA_ZABBIX_DB_PASSWORD
SELECT format('CREATE ROLE nova_split_grafana LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', :'grafana_password') \gexec
SELECT format('CREATE ROLE nova_split_zabbix LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', :'zabbix_password') \gexec
GRANT nova_split_grafana TO CURRENT_USER WITH SET TRUE;
GRANT nova_split_zabbix TO CURRENT_USER WITH SET TRUE;
CREATE DATABASE nova_split_grafana OWNER nova_split_grafana;
CREATE DATABASE nova_split_zabbix OWNER nova_split_zabbix;
REVOKE CONNECT ON DATABASE nova_split_grafana FROM PUBLIC;
REVOKE CONNECT ON DATABASE nova_split_zabbix FROM PUBLIC;
SELECT pg_advisory_unlock(741602311);
SQL
then
  echo "Split DB init: failed or resources already exist; inspect sanitized evidence before retry" >&2
  exit 1
fi
for component in grafana zabbix; do
  case "$component" in
    grafana) password="$NOVA_GRAFANA_DB_PASSWORD" ;;
    zabbix) password="$NOVA_ZABBIX_DB_PASSWORD" ;;
  esac
  if ! PGUSER="nova_split_$component" PGDATABASE="nova_split_$component" PGPASSWORD="$password" \
    psql -X -Atqc "SELECT 1 FROM pg_stat_ssl WHERE pid = pg_backend_pid() AND ssl" 2>/dev/null | grep -qx 1; then
    echo "Split DB init: verified client login failed for $component" >&2
    exit 1
  fi
  unset password
done
echo "Split DB init: fresh isolated databases created and TLS client logins verified"
