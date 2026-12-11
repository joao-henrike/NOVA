import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("collector_coverage", ROOT / "monitoring/collector.py")
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class CoverageDetailsTests(unittest.TestCase):
    def test_contract_details_exclude_values_and_dimensions(self):
        specs = {key: {"namespace": "AWS/ECS", "metricName": "CPUUtilization",
                       "dimensions": {"ServiceName": "private-resource"},
                       "statistic": "Average", "period": 300}
                 for key in ("missing", "stale", "fresh", "unused")}
        specs["unused"]["dimensions"] = {"ServiceName": None}
        rows = collector.coverage_details(specs, {"stale": {1: 15}, "fresh": {999: 20}}, 1000)
        self.assertEqual([(r["key"], r["status"]) for r in rows], [("missing", "missing"), ("stale", "stale")])
        self.assertNotIn("private-resource", str(rows))
        self.assertNotIn("dimensions", str(rows))


if __name__ == "__main__":
    unittest.main()
