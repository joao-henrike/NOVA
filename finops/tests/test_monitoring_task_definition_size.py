"""Offline contract for keeping the ECS monitoring task under the API payload limit."""
import base64
import gzip
from pathlib import Path
import unittest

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
        self.assertIn(
            'printf \'%s\' "$MONITOR_BOOTSTRAP_SCRIPT_GZIP_B64" '
            '| base64 -d | gzip -dc > /tmp/bootstrap.py',
            monitoring,
        )
        self.assertNotIn('name = "MONITOR_BOOTSTRAP_SCRIPT_B64"', monitoring)

        encoded_gzip = base64.b64encode(gzip.compress(bootstrap, mtime=0))
        self.assertLess(
            len(encoded_gzip),
            int(len(bootstrap) * 0.6),
            "The monitoring bootstrap source must remain substantially smaller "
            "when embedded in the ECS task definition.",
        )


if __name__ == "__main__":
    unittest.main()
