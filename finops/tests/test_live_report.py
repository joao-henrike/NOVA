import datetime as dt
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ecs_report", ROOT / "finops/ecs_report.py")
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)
worker_spec = importlib.util.spec_from_file_location("live_worker", ROOT / "finops/cluster_worker.py")
worker = importlib.util.module_from_spec(worker_spec)
worker_spec.loader.exec_module(worker)


class LiveReportTests(unittest.TestCase):
    def sample(self):
        return {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "billing": None, "operational": None, "currency": "USD"}

    def test_live_page(self):
        page = renderer.render_live(self.sample(), 300)
        self.assertIn("location.reload()", page)
        self.assertIn("no-referrer", page)
        self.assertIn("INDISPONÍVEL", page)
        self.assertIn("publicação desatualizada", page)
        self.assertNotIn("location.reload()", renderer.render(self.sample(), renderer.tabular(self.sample())))

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            renderer.render_live(self.sample(), 1)

    def test_escaped_source(self):
        sample = self.sample()
        sample["billing"] = {"timestamp": int(dt.datetime.now(dt.timezone.utc).timestamp()),
                             "project": {"available": True, "usage": [
                                 {"service": "<script>alert(1)</script>", "usage_type": "test", "usd": 1}]}}
        page = renderer.render_live(sample, 300)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_exact_private_object(self):
        class S3:
            def put_object(self, **kwargs):
                self.args = kwargs
        s3 = S3()
        with patch.dict(sys.modules, {"ecs_report": renderer}), patch.dict(
            worker.os.environ, {"NOVA_FINOPS_REPORT_BUCKET": "private", "NOVA_FINOPS_REPORT_KMS_ARN": "key"}
        ):
            self.assertTrue(worker.publish_live_report(s3, None, None, dt.datetime.now(dt.timezone.utc)))
        self.assertEqual(s3.args["Key"], "finops/live-report.html")
        self.assertEqual(s3.args["ServerSideEncryption"], "aws:kms")
        self.assertEqual(s3.args["ContentDisposition"], "inline")
        self.assertIn("no-store", s3.args["CacheControl"])
        self.assertNotIn("ACL", s3.args)

    def test_failed_publication(self):
        class S3:
            def put_object(self, **kwargs):
                raise RuntimeError("private detail")
        with patch.dict(sys.modules, {"ecs_report": renderer}), patch.dict(
            worker.os.environ, {"NOVA_FINOPS_REPORT_BUCKET": "private", "NOVA_FINOPS_REPORT_KMS_ARN": "key"}
        ):
            self.assertFalse(worker.publish_live_report(S3(), None, None, dt.datetime.now(dt.timezone.utc)))
