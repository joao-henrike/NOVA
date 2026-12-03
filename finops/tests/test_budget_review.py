import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import budget_review


class BudgetReviewTests(unittest.TestCase):
    def test_configuration_and_privacy(self):
        def fake(service, op, **kw):
            self.assertEqual(service,"budgets")
            if op=="describe-budget":
                return {"Budget":{"BudgetLimit":{"Amount":"50","Unit":"USD"},"BudgetType":"COST","TimeUnit":"MONTHLY"}}
            if op=="describe-notifications-for-budget":
                return {"Notifications":[{"NotificationType":n,"ComparisonOperator":"GREATER_THAN","Threshold":80,"ThresholdType":"PERCENTAGE"} for n in ("ACTUAL","FORECASTED")]}
            if op=="describe-subscribers-for-notification":
                return {"Subscribers":[{"Address":"private@example.test"}]}
            self.fail(op)
        result=budget_review.review(fake,"123456789012","dev",50)
        self.assertEqual(result["status"],"PASS")
        self.assertNotIn("private@example.test",str(result))
        self.assertFalse(result["delivery_verified"])
        self.assertEqual(budget_review.review(fake,"123456789012","dev",20)["status"],"REVIEW_REQUIRED")
