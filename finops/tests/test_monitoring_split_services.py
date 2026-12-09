"""Offline contracts for zero-desired split ECS service registration."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringSplitServiceRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.tf = (ROOT / "monitoring_split_services.tf").read_text()
        self.tasks = (ROOT / "monitoring_split_tasks.tf").read_text()
        self.network = (ROOT / "monitoring_split_network.tf").read_text()

    def test_service_registration_is_independently_opt_in(self):
        self.assertIn('variable "monitoring_split_service_registration_candidate"', self.tf)
        self.assertIn("default     = false", self.tf)
        self.assertIn("var.monitoring_split_task_definitions_candidate", self.tf)
        self.assertIn("var.monitoring_split_identity_candidate", self.tf)
        self.assertIn("var.monitoring_split_network_candidate", self.tf)
        self.assertIn("var.monitoring_private_discovery_candidate", self.tf)
        self.assertIn("for_each = var.monitoring_split_service_registration_candidate ? local.monitoring_split_service_names : toset([])", self.tf)

    def test_only_four_empty_fargate_service_objects_are_registered(self):
        self.assertIn('resource "aws_ecs_service" "monitoring_split"', self.tf)
        self.assertIn('toset(["zabbix-server", "zabbix-web", "grafana", "collector"])', self.tf)
        self.assertIn("desired_count       = 0", self.tf)
        self.assertIn('launch_type         = "FARGATE"', self.tf)
        self.assertIn('scheduling_strategy = "REPLICA"', self.tf)

    def test_services_bind_private_subnets_security_groups_and_cloud_map(self):
        self.assertIn("aws_subnet.private_app", self.tf)
        self.assertIn("aws_security_group.monitoring_split[each.key].id", self.tf)
        self.assertIn("aws_service_discovery_service.monitoring_split[each.key].arn", self.tf)
        self.assertIn("assign_public_ip = false", self.tf)

    def test_no_target_group_or_listener_route_is_attached(self):
        self.assertNotIn("load_balancer {", self.tf)
        self.assertNotIn("aws_lb_target_group", self.tf)
        self.assertNotIn("aws_lb_listener_rule", self.tf)
        self.assertNotIn("aws_ecs_run_task", self.tf)
        self.assertNotIn("RunTask", self.tf)

    def test_service_registration_requires_all_prior_candidate_gates(self):
        for gate in [
            "var.monitoring_split_task_definitions_candidate",
            "var.monitoring_split_identity_candidate",
            "var.monitoring_split_network_candidate",
            "var.monitoring_private_discovery_candidate",
            'var.environment == "dev"',
            'var.aws_region == "us-east-1"',
        ]:
            self.assertIn(gate, self.tf)

    def test_task_definitions_and_existing_combined_service_remain_separate(self):
        self.assertIn('resource "aws_ecs_task_definition" "monitoring_split"', self.tasks)
        current = (ROOT / "monitoring.tf").read_text()
        self.assertIn('resource "aws_ecs_service" "monitoring"', current)
        self.assertNotIn("monitoring_split", current)
