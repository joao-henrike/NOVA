import datetime as dt
import importlib.util
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

worker = load("cluster_worker")
report = load("ecs_report")


class ExpandedTests(TestCase):
    def test_month_arithmetic(self):
        self.assertEqual(worker.monthly_start(dt.date(2026, 12, 11), 12), dt.date(2025, 12, 1))
        self.assertEqual(worker.monthly_start(dt.date(2026, 1, 1), 1), dt.date(2025, 12, 1))

    def test_bounded_grouped_query(self):
        class CE:
            def get_cost_and_usage(self, **kw):
                self.kw = kw
                return {"ResultsByTime": [{"TimePeriod": {"Start": "2026-12-01"},
                    "Estimated": True, "Groups": [{"Keys": ["us-east-1", "ECS"],
                    "Metrics": {"UnblendedCost": {"Amount": "-1.5", "Unit": "USD"}}}]}]}
        ce = CE()
        with patch.object(worker, "ACCOUNT", "123456789012"):
            rows = worker.cost_breakdown(ce, dt.date(2026, 12, 1), dt.date(2026, 12, 12),
                                         ["REGION", "SERVICE"], worker.account_filter(worker.ACCOUNT))
        self.assertEqual(rows[0]["usd"], -1.5)
        self.assertTrue(rows[0]["estimated"])
        self.assertEqual(ce.kw["Metrics"], ["UnblendedCost"])

    def test_repeated_token_fails_closed(self):
        class CE:
            def get_cost_and_usage(self, **kw):
                return {"NextPageToken": "same", "ResultsByTime": []}
        with patch.object(worker, "ACCOUNT", "123456789012"), self.assertRaises(ValueError):
            worker.cost_breakdown(CE(), dt.date(2026, 12, 1), dt.date(2026, 12, 12),
                                  ["SERVICE"], worker.account_filter(worker.ACCOUNT))

    def test_fargate_scenarios(self):
        services = {worker.PREFIX+"-"+name: {"runningCount": 2 if name!="monitoring" else 1,
                    "taskDefinition": name} for name in ("frontend", "backend", "monitoring")}
        definitions = {name: {"cpu": 256, "memory": 512} for name in ("frontend", "backend", "monitoring")}
        rates = {"fargate_x86_64_vcpu": .04, "fargate_x86_64_gib": .004}
        result = worker.compute_scenarios({"services": services, "definitions": definitions}, rates)
        self.assertEqual(len(result), 4)
        self.assertAlmostEqual(result[0]["usd"], 43.8)
        self.assertAlmostEqual(result[3]["usd"], 29.2)
        self.assertEqual(worker.compute_scenarios({"services": services, "definitions": definitions}, {}), [])

    def test_fx_and_monthly_partial(self):
        payload = {"generated_at": "2026-12-11T00:00:00+00:00", "operational": None,
                   "billing": {"account": {"total_usd": 5, "available": True},
                   "extended": {"fx": {"brl_per_usd": 5, "date": "2026-12-10"},
                   "sections": {"account_monthly": {"status": "available", "rows": [
                       {"period": "2026-11-01", "keys": ["ECS"], "usd": 10, "estimated": False},
                       {"period": "2026-12-01", "keys": ["ECS"], "usd": 5, "estimated": True}]}}}}}
        tables = report.tabular(payload)
        self.assertEqual(tables["Câmbio PTAX"][1][2], 25)
        self.assertIsNone(tables["Câmbio PTAX"][2][2])
        self.assertIsNone(tables["Comparação mensal"][-1][3])
        self.assertIn("MTD parcial", tables["Comparação mensal"][-1][4])
