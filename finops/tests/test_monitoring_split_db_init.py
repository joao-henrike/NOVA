"""Offline contracts for the fresh-only split database initializer."""
from pathlib import Path
import hashlib
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class SplitDBInitTests(unittest.TestCase):
    def test_no_automatic_launch_and_scope(self):
        tf = (ROOT / "monitoring_split_db_init.tf").read_text()
        for token in ["default     = false", "monitoring_split_identity_candidate",
                      "monitoring_db_init_verify_rds_tls", "readonlyRootFilesystem = true",
                      'aws_iam_role.monitoring_split_execution["db-init"]',
                      'aws_iam_role.monitoring_split_task["db-init"]', "sha256(var.rds_ca_bundle_pem)"]:
            self.assertIn(token, tf)
        self.assertNotIn('resource "aws_ecs_service"', tf)
        self.assertNotIn("secret_string", tf)

    def test_sql_only_creates_new_roles_and_databases(self):
        sh = (ROOT / "monitoring/split-db-init.sh").read_text()
        self.assertIn("pg_advisory_lock", sh)
        self.assertLess(sh.index("Existing split resources require review"), sh.index("CREATE ROLE"))
        self.assertNotIn("ALTER ROLE", sh)
        self.assertNotIn("DROP DATABASE", sh)
        self.assertNotIn("DROP ROLE", sh)
        self.assertIn("NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS", sh)
        self.assertIn("PGSSLMODE=verify-full", sh)
        self.assertIn("pg_stat_ssl", sh)

    def test_hash_mismatch_prevents_any_psql_call(self):
        sh = (ROOT / "monitoring/split-db-init.sh").read_text()
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / "psql"
            marker = Path(temp) / "called"
            fake.write_text('#!/bin/sh\ntouch "$MARKER"\nexit 1\n')
            fake.chmod(0o700)
            env = {**os.environ, "PATH": temp + ":" + os.environ["PATH"],
                   "MARKER": str(marker), "NOVA_RDS_CA_BUNDLE": "fixture",
                   "NOVA_RDS_CA_SHA256": hashlib.sha256(b"other").hexdigest(),
                   "NOVA_GRAFANA_DB_PASSWORD": "a" * 32,
                   "NOVA_ZABBIX_DB_PASSWORD": "b" * 32}
            result = subprocess.run(["sh", "-ec", sh.replace("/tmp/nova-split-rds-ca.pem", temp + "/ca.pem")],
                                    env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("CA integrity check failed", result.stderr)
            self.assertFalse(marker.exists())
