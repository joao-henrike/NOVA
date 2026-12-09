import datetime as dt
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import secret_rotation_review as r


class RotationReviewTests(unittest.TestCase):
    def setUp(self):
        self.name = "cloudstart-dev/database/runtime"
        self.meta = {"Name": self.name, "ARN": "arn:aws:secretsmanager:us-east-1:123456789012:secret:" + self.name + "-abc123",
                     "VersionIdsToStages": {"private-version-id": ["AWSCURRENT"]},
                     "LastChangedDate": "2026-12-01T00:00:00Z"}

    def review(self):
        return r.inspect(self.meta, "123456789012", "us-east-1", self.name,
                         dt.datetime(2026,12,3,tzinfo=dt.timezone.utc))

    def test_metadata_only(self):
        result = self.review()
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertEqual(result["last_change_age_days"], 2)
        self.assertNotIn("private-version-id", str(result))
        self.assertEqual(result["execution"], "DISABLED")

    def test_pending_rotation_blocks(self):
        self.meta["VersionIdsToStages"]["new"] = ["AWSPENDING"]
        self.assertIn("pending_rotation_requires_review", self.review()["blockers"])

    def test_missing_current_blocks(self):
        self.meta["VersionIdsToStages"] = {}
        self.assertEqual(self.review()["status"], "BLOCKED")

    def test_account_mismatch(self):
        self.meta["ARN"] = self.meta["ARN"].replace("123456789012", "999999999999")
        with self.assertRaises(ValueError):
            self.review()
