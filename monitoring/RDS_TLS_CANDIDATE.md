# Monitoring database TLS candidate

Enable only in a distinct dev sandbox, with monitoring_readonly_candidate, monitoring_db_init_verify_rds_tls and monitoring_clients_verify_rds_tls all true. Review the public regional RDS CA bundle hash and the three same-account image digests. The existing initializer checks the CA hash and connects to RDS with verify-full before publishing the public CA to a task-scoped volume. All three database clients mount the CA read-only and wait for initializer success. Grafana uses GF_DATABASE_SSL_MODE=verify-full; Zabbix server uses ZBX_DBTLSCONNECT=verify_full; Zabbix web uses encryption and host verification. Zabbix startup libpq commands also receive PGSSLMODE and PGSSLROOTCERT.

The default remains disabled. This is configuration, not runtime acceptance. Before promotion, test correct CA and hostname, wrong CA, wrong hostname, permissions and successful database access in each pinned image. Confirm RDS pg_stat_ssl for each connection and check Grafana and Zabbix health plus existing dashboards. Do not enable on the operational account. The added dependency means that in candidate mode Grafana database initialization must succeed before either Zabbix component starts. Roll back only using the reviewed prior task definition and verify the old service and collector health.

References:
- https://grafana.com/docs/grafana/latest/setup-grafana/configure-grafana/
- https://www.zabbix.com/documentation/7.4/en/manual/appendix/install/db_encrypt/postgres
- https://github.com/zabbix/zabbix-docker/blob/7.4/env_vars/.env_web
