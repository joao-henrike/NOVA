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


class IntegratedAcceptanceTests(unittest.TestCase):
    def test_collection_fresh_and_partial(self):
        import json
        now=10000
        cycle={"event":"nova_monitoring_cycle","status":"degraded","errors":0,
               "expected":4,"available":3,"fresh":2,"stale":1,"missing":1,"not_applicable":1}
        event={"timestamp":9999000,"message":json.dumps(cycle)}
        self.assertEqual(a.collection_check([event],now)["fresh"],2)
        with self.assertRaises(ValueError):
            a.collection_check([event],now+1800)
        retry={"timestamp":10000000,"message":json.dumps({"event":"nova_monitoring_retry","status":"failed"})}
        with self.assertRaises(ValueError):
            a.collection_check([event,retry],now)

    def test_inconsistent_counts_rejected(self):
        import json
        event={"timestamp":9999000,"message":json.dumps({"event":"nova_monitoring_cycle","status":"ok",
          "errors":0,"expected":2,"available":1,"fresh":1,"stale":0,"missing":1,"not_applicable":0})}
        with self.assertRaises(ValueError):
            a.collection_check([event],10000)

    def test_monitoring_container_contract(self):
        containers=[{"name":name,"lastStatus":"RUNNING","healthStatus":"HEALTHY"} for name in
                    ("grafana","zabbix-web","zabbix-server","monitoring-bootstrap")]
        containers.append({"name":"grafana-db-init","lastStatus":"STOPPED","exitCode":0})
        response={"tasks":[{"taskDefinitionArn":"rev","lastStatus":"RUNNING","healthStatus":"HEALTHY",
                            "taskArn":"task","containers":containers}]}
        self.assertEqual(a.monitoring_task_check(response,"rev"),"task")
        containers[-1]["exitCode"]=1
        with self.assertRaises(ValueError): a.monitoring_task_check(response,"rev")

    def test_plan_private_hash(self):
        import hashlib
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/"plan.json"
            raw=json.dumps({"complete":True,"prior_state":{"values":{}},"resource_changes":[]}).encode()
            path.write_bytes(raw)
            path.chmod(0o600)
            self.assertFalse(a.plan_artifact(path,hashlib.sha256(raw).hexdigest())["provenance_verified"])
            with self.assertRaises(ValueError):a.plan_artifact(path,"0"*64)
            path.chmod(0o644)
            with self.assertRaises(ValueError):a.plan_artifact(path,hashlib.sha256(raw).hexdigest())

    def test_http_contract_and_summary(self):
        from types import SimpleNamespace
        def fake(args,**kwargs):
            return SimpleNamespace(returncode=0,stdout="401" if args[-1].endswith("/api/items") else "200")
        self.assertEqual(a.http_contract("example.com",True,fake)["routes_checked"],6)
        self.assertEqual(a.summary([{"status":"PASS"},{"status":"SKIP"}])[1],"PARTIAL")
        self.assertEqual(a.summary([{"status":"WARN"},{"status":"FAIL"}])[1],"FAIL")
