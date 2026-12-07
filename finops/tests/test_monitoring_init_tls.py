"""Offline verification of the Grafana database init TLS shell contract."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MonitoringInitTLSTests(unittest.TestCase):
    def check_profile(self, enabled, pem, digest):
        tf = (ROOT / "monitoring.tf").read_text()
        setup = tf.split("export PGSSLMODE=require PSQL_HISTORY=/dev/null", 1)[1]
        setup = setup.split("for i in $(seq 1 60); do", 1)[0]
        setup = "export PGSSLMODE=require PSQL_HISTORY=/dev/null\n" + setup
        with tempfile.TemporaryDirectory() as directory:
            ca = Path(directory) / "ca.pem"
            setup = setup.replace("/tmp/nova-monitoring-rds-ca.pem", str(ca))
            env = {**os.environ, "NOVA_MONITORING_DB_VERIFY_TLS": enabled,
                   "NOVA_RDS_CA_BUNDLE": pem, "NOVA_RDS_CA_SHA256": digest}
            result = subprocess.run(
                ["sh", "-ec", setup + '\nprintf "%s" "$PGSSLMODE"'],
                env=env, capture_output=True, text=True, check=False)
            return result, ca.read_text() if ca.exists() else None

    def test_default_preserves_require(self):
        result, ca = self.check_profile("false", "", "")
        self.assertEqual((result.returncode, result.stdout, ca), (0, "require", None))

    def test_reviewed_ca_selects_verify_full(self):
        # Test fixture is not a certificate; libpq parsing is a separate live gate.
        pem = "test certificate bytes\n"
        result, ca = self.check_profile("true", pem, hashlib.sha256(pem.encode()).hexdigest())
        self.assertEqual((result.returncode, result.stdout, ca), (0, "verify-full", pem))

    def test_hash_mismatch_fails_before_psql(self):
        result, _ = self.check_profile("true", "changed", "0" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("integrity check failed", result.stderr)
