"""Offline identity isolation contract; does not read any credentials."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringSplitIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tf = (ROOT / "monitoring_split_identity.tf").read_text()

    def test_candidate_secret_metadata_only(self):
        self.assertIn("default     = false", self.tf)
        self.assertIn("recovery_window_in_days = 30", self.tf)
        self.assertIn("prevent_destroy = true", self.tf)
        self.assertNotIn('resource "aws_secretsmanager_secret_version"', self.tf)
        self.assertNotIn('resource "aws_secretsmanager_secret_rotation"', self.tf)
        self.assertIn("var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id", self.tf)

    def test_split_tls_secret_slots_are_empty_metadata_only(self):
        expression = self.tf.split("monitoring_split_secret_keys = toset(", 1)[1].split(")", 1)[0]
        keys = set(re.findall(r'"([^"]+)"', expression))
        self.assertTrue({
            "zabbix-server-tls", "zabbix-web-tls", "grafana-zabbix-client-tls",
            "grafana-proxy-server-tls", "collector-grafana-proxy-client-tls",
            "collector-zabbix-web-client-tls", "collector-sender-tls",
        }.issubset(keys))
        self.assertEqual(len(keys), 12)
        self.assertNotIn('resource "aws_secretsmanager_secret_version"', self.tf)

    def test_secret_assignment_least_privilege(self):
        block = self.tf.split("monitoring_split_secret_access = {", 1)[1].split("}", 1)[0]
        actual = {key: set(re.findall(r'"([^"]+)"', value))
                  for key, value in re.findall(r'([\w-]+)\s*=\s*\[(.*?)\]', block)}
        self.assertEqual(actual, {
            "grafana": {"grafana-admin", "grafana-db", "grafana-encryption", "grafana-zabbix-client-tls", "grafana-proxy-server-tls"},
            "zabbix-server": {"zabbix-db", "zabbix-server-tls"},
            "zabbix-web": {"zabbix-db", "zabbix-web-tls"},
            "collector": {"grafana-admin", "zabbix-api", "grafana-zabbix-client-tls", "collector-sender-tls", "collector-grafana-proxy-client-tls", "collector-zabbix-web-client-tls"},
            "db-init": {"grafana-db", "zabbix-db"},
        })
        self.assertIn('each.key == "db-init" ? [aws_db_instance.monitoring.master_user_secret[0].secret_arn]', self.tf)
        self.assertNotIn('"zabbix-server-tls"]', self.tf.split('collector     =', 1)[1].split("\n", 1)[0])
        self.assertNotIn("aws_secretsmanager_secret.grafana_admin.arn", self.tf)

    def test_separate_roles_and_constrained_trust(self):
        for token in ['resource "aws_iam_role" "monitoring_split_execution"',
                      'resource "aws_iam_role" "monitoring_split_task"',
                      '"aws:SourceAccount"', '"aws:SourceArn"', '"ecs-tasks.amazonaws.com"']:
            self.assertIn(token, self.tf)
        self.assertIn("aws_iam_role_policy.ecs_monitoring_metrics.policy", self.tf)
        self.assertNotIn("secretsmanager:PutSecretValue", self.tf)
        self.assertNotIn("secretsmanager:RotateSecret", self.tf)
