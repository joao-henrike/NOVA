import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import rds_restore_execute as r
import grafana_external_probe as g


class RestoreExecutionTests(unittest.TestCase):
    def setUp(self):
        self.a = SimpleNamespace(approve=None, confirm=None)
        self.p = {"account": "123456789012", "region": "us-east-1", "target": "nova-restore-test",
                  "request": ["rds", "restore-db-instance-from-db-snapshot"]}

    def test_preview_does_not_mutate(self):
        with patch.object(r, "plan", return_value=self.p), patch.object(r, "aws") as call:
            self.assertEqual(r.execute(self.a, call)["status"], "PREVIEW_ONLY")
            call.assert_not_called()

    def test_wrong_hash_or_confirmation_does_not_mutate(self):
        with patch.object(r, "plan", return_value=self.p), patch.object(r, "aws") as call:
            self.a.approve = "wrong"
            with self.assertRaises(ValueError):
                r.execute(self.a, call)
            self.a.approve = r.fingerprint(self.p)
            with self.assertRaises(ValueError):
                r.execute(self.a, call)
            call.assert_not_called()

    def test_changed_plan_does_not_mutate(self):
        self.a.approve = r.fingerprint(self.p)
        self.a.confirm = "RESTORE 123456789012 nova-restore-test"
        with patch.object(r, "plan", side_effect=[self.p, {**self.p, "target":"changed"}]), patch.object(r, "aws") as call:
            with self.assertRaises(ValueError):
                r.execute(self.a, call)
            call.assert_not_called()

    def test_exact_approval_only_one_restore(self):
        self.a.approve = r.fingerprint(self.p)
        self.a.confirm = "RESTORE 123456789012 nova-restore-test"
        with patch.object(r, "plan", return_value=self.p), patch.object(r, "aws") as call:
            call.return_value = {"DBInstance":{"DBInstanceIdentifier":self.p["target"],"DBInstanceStatus":"creating"}}
            self.assertEqual(r.execute(self.a, call)["data_validation"], "PENDING")
            call.assert_called_once_with("us-east-1", *self.p["request"])


class ExternalProbeTests(unittest.TestCase):
    def test_per_ip_preserves_https_hostname(self):
        calls = []
        def run(args, **kwargs):
            calls.append(args)
            return SimpleNamespace(returncode=0, stdout='{"database":"ok"}\n200 0.5')
        result = g.run_probe("example.elb.amazonaws.com", "grafana.example.com",
                            lambda _: ["8.8.8.8", "1.1.1.1"], run)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(calls), 6)
        self.assertIn("grafana.example.com:443:8.8.8.8", calls[2])
        self.assertNotIn("-k", calls[2])

    def test_private_resolution_rejected(self):
        with self.assertRaises(ValueError):
            g.run_probe("example.elb.amazonaws.com", resolve=lambda _: ["127.0.0.1"])

    def test_bad_database_fails(self):
        def run(args, **kwargs):
            return SimpleNamespace(returncode=0, stdout='{"database":"failed"}\n200 0.1')
        self.assertEqual(g.run_probe("example.elb.amazonaws.com", resolve=lambda _: ["8.8.8.8"], run=run)["status"], "FAIL")
