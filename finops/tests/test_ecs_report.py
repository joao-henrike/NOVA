import datetime as dt
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

worker = load("cluster_worker")
report = load("ecs_report")


class ECSReportTests(unittest.TestCase):
    def test_cost_scopes_remain_separate_and_negative_values_preserved(self):
        now = dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)
        day = now.date()
        rows = [{"day": day, "service": "EC2", "usage": "NAT", "amount": 5},
                {"day": day, "service": "EC2", "usage": "NAT", "amount": -1}]
        result = worker.billing_report(rows, {day: True}, [], {day: True}, now, {})
        self.assertEqual(result["account"]["total_usd"], 4)
        self.assertEqual(result["account"]["usage"][0]["usd"], 4)
        self.assertIsNone(result["project"]["total_usd"])
        self.assertTrue(result["account"]["days"][0]["estimated"])

    def test_usage_rate_requires_consistent_known_units(self):
        now = dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)
        day = now.date()
        rows = [{"day": day, "service": "Amazon CloudWatch", "usage": "DataProcessing-Bytes",
                 "amount": 1, "quantity": 2, "unit": "GB"}]
        result = worker.billing_report(rows, {day: False}, [], {}, now, {})
        self.assertEqual(result["account"]["usage"][0]["effective_usd_per_unit"], 0.5)
        rows.append({**rows[0], "unit": "Bytes"})
        result = worker.billing_report(rows, {day: False}, [], {}, now, {})
        self.assertIsNone(result["account"]["usage"][0]["quantity"])

    def test_log_missing_is_not_zero(self):
        class CW:
            def get_metric_statistics(self, **kwargs):
                if kwargs["MetricName"] == "IncomingBytes":
                    return {"Datapoints": [{"Timestamp": kwargs["StartTime"], "Sum": 0}]}
                return {"Datapoints": []}
        result = worker.log_usage(CW(), dt.datetime(2026, 12, 11, 1, 17, tzinfo=dt.timezone.utc))
        self.assertEqual(len(result["groups"]), 6)
        self.assertEqual(result["groups"][0]["incoming_bytes"], 0)
        self.assertIsNone(result["groups"][0]["incoming_events"])

    def test_private_exports_escape_html_and_formulas(self):
        payload = {"generated_at": "2026-12-11T01:00:00+00:00", "currency": "USD",
                   "operational": None, "billing": {"timestamp": 1796950800,
                   "account": {"total_usd": -2, "usage": [{"service": "<script>alert(1)</script>", "usage_type": "=1+1", "usd": -2}]}}}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "out"
            report.export(payload, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            content = (path / "report.html").read_text()
            self.assertNotIn("<script>alert(1)</script>", content)
            self.assertIn("&lt;script&gt;", content)
            self.assertIn("'=1+1", (path / "table-02.csv").read_text())
            with zipfile.ZipFile(path / "report.xlsx") as z:
                for name in z.namelist():
                    ET.fromstring(z.read(name))
                self.assertIn('t="inlineStr"', z.read("xl/worksheets/sheet2.xml").decode())
            with self.assertRaises(FileExistsError):
                report.export(payload, path)

    def test_report_schema_and_freshness(self):
        timestamp = int(dt.datetime.now(dt.timezone.utc).timestamp())
        payload = {"event": report.EVENTS[0], "version": 1, "currency": "USD", "timestamp": timestamp}
        self.assertTrue(report.valid_report(payload, report.EVENTS[0]))
        self.assertFalse(report.valid_report({**payload, "timestamp": 1}, report.EVENTS[0]))
        self.assertFalse(report.valid_report(payload, report.EVENTS[1]))

    def test_storage_is_encrypted_and_never_logs_payload(self):
        from unittest.mock import Mock, patch
        client = Mock()
        payload = {"event": "nova_finops_billing_report", "account": {"total_usd": 12}}
        with patch.dict(worker.os.environ, {"NOVA_FINOPS_REPORT_BUCKET": "example-bucket",
                                           "NOVA_FINOPS_REPORT_KMS_ARN": "example-key"}), patch("builtins.print") as log:
            self.assertTrue(worker.persist_report(client, payload))
            log.assert_not_called()
            args = client.put_object.call_args.kwargs
            self.assertEqual(args["Key"], "finops/latest-billing.json")
            self.assertEqual(args["ServerSideEncryption"], "aws:kms")
            self.assertEqual(args["SSEKMSKeyId"], "example-key")
            client.put_object.side_effect = RuntimeError("private financial payload")
            self.assertFalse(worker.persist_report(client, payload))
            self.assertNotIn("private financial payload", str(log.call_args))


if __name__ == "__main__":
    unittest.main()
