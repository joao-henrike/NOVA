"""Offline contracts for explicit Zabbix API credential lifecycle modes."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ZabbixCredentialLifecycleTests(unittest.TestCase):
    def test_python_has_no_derived_or_grafana_reused_zabbix_password(self):
        bootstrap = (ROOT / "monitoring/bootstrap.py").read_text()
        self.assertNotIn("hashlib", bootstrap)
        self.assertNotIn("NOVA-ZABBIX:", bootstrap)
        self.assertIn('password = env.get("ZABBIX_PASSWORD")', bootstrap)
        self.assertIn('mode not in {"fresh", "legacy", "steady"}', bootstrap)
        self.assertIn('if mode == "legacy":', bootstrap)
        self.assertIn('elif mode == "fresh":', bootstrap)
        self.assertIn('automatic default-password fallback is disabled', bootstrap)

    def test_terraform_requires_explicit_mode_and_separates_legacy_secret(self):
        variables = (ROOT / "variables.tf").read_text()
        monitoring = (ROOT / "monitoring.tf").read_text()
        self.assertIn('default     = "disabled"', variables)
        self.assertIn('contains(["disabled", "fresh", "legacy", "steady"]', variables)
        self.assertIn("zabbix_legacy_rotation_approved", variables)
        self.assertIn("zabbix_legacy_api_password", variables)
        self.assertIn('var.zabbix_api_password_mode == "legacy"', monitoring)
        self.assertIn('zabbix_legacy_password = var.zabbix_legacy_api_password', monitoring)
        self.assertIn('name      = "ZABBIX_LEGACY_PASSWORD"', monitoring)
        self.assertIn('name      = "ZABBIX_PASSWORD"', monitoring)
        self.assertIn('name = "ZABBIX_PASSWORD_MODE"', monitoring)
        self.assertIn('condition     = var.zabbix_api_password_mode != "disabled"', monitoring)
        self.assertIn("prevent_destroy = true", monitoring)
        self.assertIn("ignore_changes  = [input]", monitoring)

    def test_secret_legacy_field_is_opt_in_and_two_phase(self):
        monitoring = (ROOT / "monitoring.tf").read_text()
        self.assertIn('var.zabbix_api_password_mode == "legacy" ? {', monitoring)
        self.assertIn("var.zabbix_legacy_rotation_approved", monitoring)
        self.assertIn("var.zabbix_legacy_api_password != var.zabbix_initial_api_password", monitoring)
        self.assertIn('var.zabbix_api_password_mode == "steady"', monitoring)
        self.assertIn('error_message = "Persisted Zabbix API credential differs;', monitoring)

    def test_local_compose_uses_explicit_fresh_mode(self):
        compose = (ROOT / "docker-compose.monitoring.yml").read_text()
        self.assertIn("ZABBIX_PASSWORD:", compose)
        self.assertIn("ZABBIX_PASSWORD_MODE: fresh", compose)


if __name__ == "__main__":
    unittest.main()
