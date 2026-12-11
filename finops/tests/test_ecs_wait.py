import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("wait_ecs", ROOT / "scripts/wait-ecs-stable.py")
wait_ecs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wait_ecs)


class ECSWaitTests(unittest.TestCase):
    def payload(self, state="COMPLETED", running=1, pending=0):
        return {"services": [{"serviceName": "monitoring", "status": "ACTIVE",
                              "desiredCount": 1, "runningCount": running,
                              "pendingCount": pending,
                              "deployments": [{"status": "PRIMARY", "rolloutState": state}]}]}

    def test_completed(self):
        self.assertTrue(wait_ecs.evaluate(self.payload(), ["monitoring"]))

    def test_pending(self):
        self.assertFalse(wait_ecs.evaluate(self.payload("IN_PROGRESS", 0, 1), ["monitoring"]))

    def test_draining(self):
        payload = self.payload()
        payload["services"][0]["deployments"].append({"status": "ACTIVE", "rolloutState": "COMPLETED"})
        self.assertFalse(wait_ecs.evaluate(payload, ["monitoring"]))

    def test_failed(self):
        with self.assertRaises(RuntimeError):
            wait_ecs.evaluate(self.payload("FAILED"), ["monitoring"])

    def test_missing(self):
        with self.assertRaises(RuntimeError):
            wait_ecs.evaluate({"services": [], "failures": [{"reason": "MISSING"}]}, ["monitoring"])

    def test_cost_explorer_operation_arns(self):
        source = (ROOT / "monitoring.tf").read_text()
        for action in ("GetCostAndUsage", "GetCostForecast"):
            self.assertIn('Action   = ["ce:' + action + '"]', source)
            self.assertIn('arn:aws:ce:${var.aws_region}:${data.aws_caller_identity.current.account_id}:/' + action, source)
        self.assertIn('billing:GetBillingViewData', source)
