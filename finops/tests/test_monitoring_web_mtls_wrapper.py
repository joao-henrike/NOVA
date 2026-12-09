"""Static contract for the optional Zabbix Web mTLS wrapper; no certificate material."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "monitoring/nginx/zabbix-web-mtls-server-ssl.conf"


class ZabbixWebMtlsWrapperTests(unittest.TestCase):
    def test_server_ssl_include_preserves_upstream_tls_and_requires_client_certificate(self):
        config = CONFIG.read_text()
        self.assertIn("ssl_certificate     /etc/ssl/nginx/ssl.crt;", config)
        self.assertIn("ssl_certificate_key /etc/ssl/nginx/ssl.key;", config)
        self.assertIn("ssl_dhparam         /etc/ssl/nginx/dhparam.pem;", config)
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3;", config)
        self.assertIn("ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:", config)
        self.assertIn("ssl_client_certificate /etc/ssl/nginx/client-ca.crt;", config)
        self.assertIn("ssl_verify_client on;", config)
        self.assertIn("ssl_verify_depth 2;", config)
        self.assertNotIn("ssl_verify_client optional", config)
        self.assertNotIn("ssl_verify_client off", config)

    def test_wrapper_copies_only_static_config_and_declares_tls_volume(self):
        dockerfile = (ROOT / "monitoring/Dockerfile.readonly").read_text()
        publisher = (ROOT / "scripts/publish_monitoring_images.py").read_text()
        volume_checker = (ROOT / "scripts/check-monitoring-volume-contract.py").read_text()
        terraform = (ROOT / "monitoring.tf").read_text()

        self.assertIn(
            "COPY monitoring/nginx/zabbix-web-mtls-server-ssl.conf /etc/nginx/includes/server-ssl.conf",
            dockerfile,
        )
        self.assertIn('"/etc/ssl/nginx"', dockerfile)
        self.assertIn('nginx_config = ROOT/"monitoring/nginx/zabbix-web-mtls-server-ssl.conf"', publisher)
        self.assertIn('nginx_target = context/"monitoring/nginx/zabbix-web-mtls-server-ssl.conf"', publisher)
        self.assertIn('"/etc/ssl/nginx"', volume_checker)
        self.assertIn('tls           = "/etc/ssl/nginx"', terraform)
        self.assertNotIn("ssl.crt", publisher)
        self.assertNotIn("client-ca.crt", publisher)


if __name__ == "__main__":
    unittest.main()
