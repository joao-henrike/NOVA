"""Offline guardrails for the empty private discovery namespace."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringPrivateDiscoveryTests(unittest.TestCase):
    def test_namespace_is_opt_in_and_private(self):
        tf = (ROOT / "monitoring_discovery.tf").read_text()
        self.assertIn("default     = false", tf)
        self.assertIn('resource "aws_service_discovery_private_dns_namespace"', tf)
        self.assertIn("vpc         = aws_vpc.this.id", tf)
        self.assertNotIn('resource "aws_service_discovery_public_dns_namespace"', tf)
        self.assertIn("var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id", tf)
        self.assertIn('var.environment == "dev"', tf)

    def test_no_automatic_registration(self):
        tf = (ROOT / "monitoring_discovery.tf").read_text()
        self.assertNotIn('resource "aws_service_discovery_instance"', tf)
        self.assertNotIn('resource "aws_ecs_service"', tf)
        self.assertIn('["grafana", "zabbix-web", "zabbix-server", "collector"]', tf)
