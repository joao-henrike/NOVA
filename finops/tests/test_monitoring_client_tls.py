"""Static offline contract checks; actual TLS handshake is a sandbox gate."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringClientTLSTests(unittest.TestCase):
    def test_opt_in_and_gate(self):
        variables = (ROOT / "variables.tf").read_text()
        var = variables.split('variable "monitoring_clients_verify_rds_tls" {', 1)[1].split("}", 1)[0]
        self.assertIn("default     = false", var)
        tf = (ROOT / "monitoring.tf").read_text()
        gate = tf.split("condition = !var.monitoring_clients_verify_rds_tls || (", 1)[1].split(")", 1)[0]
        self.assertIn("var.monitoring_db_init_verify_rds_tls", gate)
        self.assertIn("var.monitoring_readonly_candidate", gate)

    def test_each_client_mount_and_tls_settings(self):
        tf = (ROOT / "monitoring.tf").read_text()
        expected = {
            "grafana": ["GF_DATABASE_CA_CERT_PATH", "GF_DATABASE_SSL_MODE", '"verify-full"'],
            "zabbix-server": ["ZBX_DBTLSCONNECT", "ZBX_DBTLSCAFILE", '"verify_full"', "PGSSLROOTCERT"],
            "zabbix-web": ["ZBX_DB_ENCRYPTION", "ZBX_DB_VERIFY_HOST", "ZBX_DB_CA_FILE", "PGSSLROOTCERT"],
        }
        for component, tokens in expected.items():
            with self.subTest(component=component):
                section = tf.split('name      = "' + component + '"', 1)[1].split("healthCheck =", 1)[0]
                if component == "zabbix-server":
                    section = section.split('name      = "zabbix-web"', 1)[0]
                for token in tokens + ["monitoring-rds-trust", "readOnly      = true", 'containerName = "grafana-db-init"', 'condition     = "SUCCESS"']:
                    self.assertIn(token, section)

    def test_collector_registers_distinct_verified_mtls_contexts_before_api_clients(self):
        bootstrap = (ROOT / "monitoring/bootstrap.py").read_text()
        collector = (ROOT / "monitoring/collector.py").read_text()
        self.assertIn("HTTPS_CONTEXTS.get", bootstrap)
        self.assertIn("context.minimum_version = ssl.TLSVersion.TLSv1_2", bootstrap)
        self.assertIn("context.load_cert_chain(certfile=cert_path, keyfile=key_path)", bootstrap)
        self.assertIn("NOVA_SPLIT_MTLS_ENABLED", collector)
        self.assertIn('"ZABBIX_WEB", "GRAFANA_PROXY"', collector)
        self.assertIn("bootstrap.register_https_client(", collector)
        self.assertNotIn("CERT_NONE", bootstrap)
        self.assertNotIn("check_hostname = False", bootstrap)

    def test_bootstrap_registers_mtls_contexts_before_first_api_call(self):
        bootstrap = (ROOT / "monitoring/bootstrap.py").read_text()
        run_body = bootstrap.split("def run():", 1)[1].split('if __name__ == "__main__"', 1)[0]
        self.assertLess(run_body.index("register_https_client("), run_body.index("zabbix = Zabbix("))
        self.assertLess(run_body.index("register_https_client("), run_body.index("retry(\"Grafana HTTP health\""))
        self.assertIn('for component in ("ZABBIX_WEB", "GRAFANA_PROXY")', run_body)

    def test_ca_published_only_after_verified_init(self):
        tf = (ROOT / "monitoring.tf").read_text()
        self.assertLess(tf.index("RDS CA integrity check failed"), tf.index('cp "$PGSSLROOTCERT"'))
        self.assertIn('test "$PGSSLMODE" = verify-full', tf)
        self.assertIn("chmod 0444 /nova-rds-trust/rds-ca.pem", tf)
