import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import sandbox_acceptance as a


class SandboxTests(unittest.TestCase):
    def test_scope(self):
        cfg = {"EXPECTED_AWS_ACCOUNT_ID": "123456789012", "AWS_REGION": "us-east-1",
               "TF_STATE_BUCKET": "cloudstart-nova-terraform-state-123456789012",
               "TF_STATE_KEY": "cloudstart/dev/terraform.tfstate"}
        self.assertEqual(a.scope(cfg, "123456789012", "999999999999", "123456789012"), "123456789012")
        with self.assertRaises(ValueError):
            a.scope(cfg, "123456789012", "123456789012", "123456789012")
        with self.assertRaises(ValueError):
            a.scope(cfg, "123456789012", "999999999999", "999999999999")

    def test_budget(self):
        budget = {"BudgetType": "COST", "TimeUnit": "MONTHLY", "BudgetLimit": {"Unit": "USD", "Amount": "50"},
                  "CalculatedSpend": {"ActualSpend": {"Unit": "USD", "Amount": "10"}}}
        self.assertEqual(a.budget_check(budget, 50)["limit_usd"], "50")
        for cap in (20, "NaN", "Infinity"):
            with self.assertRaises(ValueError):
                a.budget_check(budget, cap)

    def test_services(self):
        services = []
        for name, n in (("frontend", 2), ("backend", 2), ("monitoring", 1)):
            services.append({"serviceName": "cloudstart-dev-" + name, "status": "ACTIVE",
                             "desiredCount": n, "runningCount": n, "pendingCount": 0, "taskDefinition": "revision",
                             "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED", "taskDefinition": "revision"}]})
        self.assertEqual(sum(a.services_check({"services": services}).values()), 5)
        services[0]["runningCount"] = 1
        with self.assertRaises(ValueError):
            a.services_check({"services": services})

    def test_targets(self):
        self.assertEqual(a.targets_check([{"TargetHealth": {"State": "healthy"}}], 1), 1)
        with self.assertRaises(ValueError):
            a.targets_check([{"TargetHealth": {"State": "draining"}}], 1)

    def test_databases(self):
        databases = [{"DBInstanceIdentifier": name, "DBInstanceStatus": "available",
                      "StorageEncrypted": True, "PubliclyAccessible": False, "Engine": "postgres"}
                     for name in ("cloudstart-dev-db", "cloudstart-dev-monitoring-db")]
        self.assertEqual(a.databases_check(databases)["available_private_encrypted"], 2)
        databases[0]["PubliclyAccessible"] = True
        with self.assertRaises(ValueError):
            a.databases_check(databases)

    def test_plan(self):
        plan = {"complete": True, "prior_state": {"values": {}}, "resource_changes": []}
        self.assertEqual(a.plan_check(plan)["managed_changes"], 0)
        with self.assertRaises(ValueError):
            a.plan_check({"resource_changes": []})
        plan["resource_changes"] = [{"mode": "managed", "change": {"actions": ["delete", "create"]}}]
        with self.assertRaises(ValueError):
            a.plan_check(plan)
