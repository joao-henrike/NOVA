import pathlib
import re
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[2]

class NotificationContracts(unittest.TestCase):
    def test_opt_in_and_no_subscription(self):
        self.assertRegex((ROOT/"variables.tf").read_text(),r'variable "enable_managed_notification_topics"\s*\{[^}]*default\s*=\s*false')
        s=(ROOT/"notification_topics.tf").read_text()
        self.assertNotIn('resource "aws_sns_topic_subscription"',s)
        self.assertIn("var.observability_cost_approved",s)
        self.assertIn("kms_master_key_id",s)
    def test_separate_producers_and_scoped_topic(self):
        s=(ROOT/"notification_topics.tf").read_text()
        for marker in ("cloudwatch.amazonaws.com","budgets.amazonaws.com","aws:SourceAccount","aws:SourceArn","enable_key_rotation","prevent_destroy"):
            self.assertIn(marker,s)
