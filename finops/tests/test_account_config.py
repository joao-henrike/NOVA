"""Offline account selection and local deployment cache guard contracts."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from nova_config import load_config

class AccountConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "mock").mkdir()
        for name in ("configure-account.sh", "bind-deployment-scope.sh"):
            shutil.copy(ROOT / "scripts" / name, self.root / "scripts" / name)
        aws = self.root / "mock" / "aws"
        aws.write_text('#!/bin/sh\n[ "$1 $2" = "sts get-caller-identity" ] || exit 90\nprintf "%s\\n" "$MOCK_ACCOUNT"\n')
        aws.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.root / "mock") + ":" + os.environ["PATH"],
                        MOCK_ACCOUNT="111111111111", EXPECTED_AWS_ACCOUNT_ID="111111111111",
                        AWS_REGION="us-east-1", TF_STATE_BUCKET="example-111111111111",
                        TF_STATE_KEY="cloudstart/dev/terraform.tfstate")

    def invoke(self, script, *args):
        return subprocess.run(["bash", str(self.root / "scripts" / script), *args],
                              env=self.env, capture_output=True, text=True)

    def test_generate_and_repeat_without_tracked_changes(self):
        for _ in range(2):
            result = self.invoke("configure-account.sh", "111111111111")
            self.assertEqual(result.returncode, 0, result.stderr)
        dest = self.root / ".deploy" / "account-111111111111.env"
        self.assertEqual(load_config(dest)["EXPECTED_AWS_ACCOUNT_ID"], "111111111111")
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.root / "config").exists())

    def test_mismatch_refused(self):
        result = self.invoke("configure-account.sh", "222222222222")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / ".deploy").exists())

    def test_scope_change_refused(self):
        self.assertEqual(self.invoke("bind-deployment-scope.sh").returncode, 0)
        self.assertEqual(self.invoke("bind-deployment-scope.sh").returncode, 0)
        self.env.update(MOCK_ACCOUNT="222222222222", EXPECTED_AWS_ACCOUNT_ID="222222222222")
        self.assertNotEqual(self.invoke("bind-deployment-scope.sh").returncode, 0)

    def test_unbound_secret_cache_refused(self):
        dest = self.root / ".deploy"
        dest.mkdir()
        (dest / "grafana-admin-password").write_text("test-fixture-not-a-real-secret")
        self.assertNotEqual(self.invoke("bind-deployment-scope.sh").returncode, 0)
        self.assertTrue((dest / "grafana-admin-password").exists())

if __name__ == "__main__":
    unittest.main()
