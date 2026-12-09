"""Offline checks for the split monitoring network foundation."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringSplitNetworkTests(unittest.TestCase):
    def setUp(self):
        self.tf = (ROOT / "monitoring_split_network.tf").read_text()

    def test_cloud_map_omits_deprecated_custom_health_threshold(self):
        self.assertNotIn("health_check_custom_config", self.tf)
        self.assertNotIn("failure_threshold", self.tf)

    def test_private_candidate_gates(self):
        self.assertIn("default     = false", self.tf)
        self.assertIn("var.monitoring_private_discovery_candidate", self.tf)
        self.assertIn('var.environment == "dev"', self.tf)
        self.assertIn("var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id", self.tf)
        self.assertNotIn('resource "aws_ecs_service"', self.tf)
        self.assertNotIn('resource "aws_service_discovery_instance"', self.tf)

    def test_network_edges_have_only_reviewed_ports(self):
        edges = set(re.findall(r'source = "([^"]+)", target = "([^"]+)", port = ([\w.]+)', self.tf))
        self.assertEqual(edges, {
            ("collector", "grafana", "8443"),
            ("collector", "zabbix-web", "8443"),
            ("grafana", "zabbix-web", "8443"),
            ("collector", "zabbix-server", "10051"),
            ("zabbix-web", "zabbix-server", "10051"),
            ("zabbix-server", "zabbix-web", "8080"),
            ("zabbix-server", "grafana", "var.grafana_container_port"),
        })
        self.assertEqual(self.tf.count('cidr_ipv4         = "0.0.0.0/0"'), 1)
        self.assertNotIn("port = 80 }", self.tf)
        self.assertIn("port = 8080", self.tf)
        self.assertIn("port = var.grafana_container_port", self.tf)
        self.assertIn("referenced_security_group_id = aws_security_group.monitoring_split[each.value.source].id", self.tf)

    def test_collector_has_no_database_access(self):
        db = re.search(r'monitoring_split_db_clients = toset\(\[(.*?)\]\)', self.tf).group(1)
        self.assertNotIn("collector", db)
        self.assertIn('"db-init"', db)
        self.assertIn("from_port                    = 5432", self.tf)

    def test_alb_reaches_only_grafana_http_listener(self):
        rule = self.tf.split('resource "aws_vpc_security_group_ingress_rule" "monitoring_split_grafana_from_alb"', 1)[1]
        rule = rule.split('output "monitoring_split_security_group_ids"', 1)[0]
        self.assertIn('referenced_security_group_id = aws_security_group.alb.id', rule)
        self.assertIn("var.grafana_container_port", rule)
        self.assertNotRegex(rule, r"from_port\s*=\s*8443")
        self.assertNotRegex(rule, r"to_port\s*=\s*8443")
        self.assertIn("var.enable_public_alb", rule)

    def test_registry_is_private_and_no_public_ingress(self):
        self.assertIn('type = "A"', self.tf)
        self.assertIn('routing_policy = "MULTIVALUE"', self.tf)
        self.assertIn("aws_service_discovery_private_dns_namespace.monitoring", self.tf)
        self.assertIn("aws_security_group.alb", self.tf)
        self.assertIn("monitoring_split_grafana_from_alb", self.tf)
        self.assertIn("var.enable_public_alb", self.tf)
        self.assertNotIn("assign_public_ip", self.tf)
