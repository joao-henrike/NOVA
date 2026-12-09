from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class MonitoringSplitOptionalSecretTests(unittest.TestCase):
    def test_split_task_secret_arns_are_safe_when_candidate_is_disabled(self):
        source = (ROOT / "monitoring_split_tasks.tf").read_text(encoding="utf-8")
        matches = [
            (line_number, line)
            for line_number, line in enumerate(source.splitlines(), start=1)
            if 'aws_secretsmanager_secret.monitoring_split[' in line
        ]

        self.assertTrue(matches, "Expected split monitoring secret references")
        for line_number, line in matches:
            with self.subTest(line=line_number):
                self.assertIn(
                    'try(aws_secretsmanager_secret.monitoring_split[',
                    line,
                    "Optional split secret references must tolerate an empty for_each map",
                )
                self.assertIn(', "")', line)

    def test_split_task_registration_remains_explicitly_gated(self):
        source = (ROOT / "monitoring_split_tasks.tf").read_text(encoding="utf-8")
        self.assertIn(
            'for_each = var.monitoring_split_task_definitions_candidate ? toset(',
            source,
        )
        self.assertIn(
            'var.monitoring_split_identity_candidate &&',
            source,
        )


if __name__ == "__main__":
    unittest.main()
