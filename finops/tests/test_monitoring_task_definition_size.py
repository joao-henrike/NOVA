"""Offline contract for keeping the ECS monitoring task under the API payload limit."""
import base64
import gzip
from pathlib import Path
import unittest
import importlib.util
import json

ROOT = Path(__file__).resolve().parents[2]


class MonitoringTaskDefinitionSizeTests(unittest.TestCase):
    def test_bootstrap_script_is_gzip_compressed_before_embedding(self):
        monitoring = (ROOT / "monitoring.tf").read_text(encoding="utf-8")
        bootstrap = (ROOT / "monitoring" / "bootstrap.py").read_bytes()

        self.assertIn(
            'name = "MONITOR_BOOTSTRAP_SCRIPT_GZIP_B64", '
            'value = base64gzip(file("${path.module}/monitoring/bootstrap.py"))',
            monitoring,
        )
        self.assertIn("MONITOR_BOOTSTRAP_SCRIPT_GZIP_B64", monitoring)
        self.assertIn("| base64 -d | gzip -dc > /tmp/bootstrap.py", monitoring)
        self.assertNotIn('name = "MONITOR_BOOTSTRAP_SCRIPT_B64"', monitoring)

        encoded_gzip = base64.b64encode(gzip.compress(bootstrap, mtime=0))
        self.assertLess(
            len(encoded_gzip),
            int(len(bootstrap) * 0.6),
            "The monitoring bootstrap source must remain substantially smaller "
            "when embedded in the ECS task definition.",
        )


    def test_catalog_not_embedded_in_monolithic_task(self):
        monitoring = (ROOT / "monitoring.tf").read_text()
        self.assertNotIn('name = "NOVA_ZABBIX_CATALOG_B64"', monitoring)
        self.assertIn('name = "NOVA_DASHBOARD_SHA256"', monitoring)

    def test_catalog_recreated_from_verified_dashboard_bundle(self):
        from monitoring import collector
        root = ROOT / "monitoring/grafana"
        manifest = json.loads((root / "manifest.json").read_text())
        dashboards = [json.loads((root / d["path"]).read_text()) for d in manifest["dashboards"]]
        catalog = collector.catalog_from_dashboards(dashboards)
        self.assertEqual(len(catalog), 30)
        self.assertTrue(all(d["panels"] for d in catalog))
        specs, items, docs = collector.inventory(catalog, {})
        self.assertGreater(len(specs), 100)
        self.assertEqual(len(docs), 30)

    def test_finops_worker_is_externalized(self):
        monitoring = (ROOT / "monitoring.tf").read_text()
        self.assertNotIn('name = "NOVA_FINOPS_WORKER_GZIP_B64"', monitoring)
        self.assertIn('filesha256("${path.module}/finops/cluster_worker.py")', monitoring)
        self.assertIn('aws_s3_object.finops_worker.key', monitoring)
        loader = (ROOT / "finops/worker_loader.py").read_text()
        self.assertIn("hashlib.sha256(raw).hexdigest() != expected", loader)
        self.assertIn("ExpectedBucketOwner", loader)
        self.assertLess(len(loader.encode()), 2000)

    def test_plan_size_gate_rejects_unknown_and_oversize(self):
        spec = importlib.util.spec_from_file_location("task_size", ROOT / "scripts/check-monitoring-task-size.py")
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        change = {"actions": ["create", "delete"], "after": {"container_definitions": '[{"name":"ok"}]'}}
        plan = {"resource_changes": [{"address": checker.ADDRESS, "change": change}]}
        self.assertTrue(checker.check(plan))
        change["after"]["container_definitions"] = json.dumps([{"name": "test", "value": "x" * 65536}])
        with self.assertRaises(ValueError):
            checker.check(plan)
        change["after"]["container_definitions"] = None
        with self.assertRaises(ValueError):
            checker.check(plan)


if __name__ == "__main__":
    unittest.main()
