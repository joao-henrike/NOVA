import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import sns_delivery_review as s

class SnsReviewTests(unittest.TestCase):
    def setUp(self):
        self.account="123456789012"
        self.topic="arn:aws:sns:us-east-1:123456789012:alerts"
        self.source="arn:aws:cloudwatch:us-east-1:123456789012:alarm:cloudstart-dev-collector-cycle-failure"
    def statement(self):
        return {"Effect":"Allow","Principal":{"Service":"cloudwatch.amazonaws.com"},
                "Action":"sns:Publish","Resource":self.topic,
                "Condition":{"StringEquals":{"aws:SourceAccount":self.account},"ArnEquals":{"aws:SourceArn":self.source}}}
    def test_scoped_policy(self):
        r=s.policy_review({"Statement":[self.statement()]},self.topic,self.account,"cloudwatch.amazonaws.com",[self.source])
        self.assertTrue(r["all_sources_recognized"])
        self.assertFalse(r["manual_policy_review_required"])
    def test_broad_policy_not_accepted(self):
        p=self.statement()
        p["Condition"]["ArnEquals"]["aws:SourceArn"]="*"
        r=s.policy_review({"Statement":[p]},self.topic,self.account,"cloudwatch.amazonaws.com",[self.source])
        self.assertFalse(r["all_sources_recognized"])
        self.assertTrue(r["manual_policy_review_required"])
    def test_deny_requires_review(self):
        p=self.statement()
        r=s.policy_review({"Statement":[p,{**p,"Effect":"Deny"}]},self.topic,self.account,"cloudwatch.amazonaws.com",[self.source])
        self.assertTrue(r["manual_policy_review_required"])
    def test_budget_documented_source(self):
        source="arn:aws:budgets::"+self.account+":budget/cloudstart-dev-monthly-cost"
        p=self.statement()
        p["Principal"]={"Service":"budgets.amazonaws.com"}
        p["Condition"]={"StringEquals":{"aws:SourceAccount":self.account},"ArnLike":{"aws:SourceArn":"arn:aws:budgets::"+self.account+":*"}}
        self.assertTrue(s.policy_review({"Statement":[p]},self.topic,self.account,"budgets.amazonaws.com",[source])["all_sources_recognized"])
    def test_subscription_metadata_not_delivery(self):
        def call(region,service,operation,*args):
            if operation=="list-subscriptions-by-topic":
                return {"Subscriptions":[{"SubscriptionArn":self.topic+":id","TopicArn":self.topic,"Owner":self.account},{"SubscriptionArn":"PendingConfirmation"}]}
            return {"Attributes":{"TopicArn":self.topic,"Owner":self.account,"PendingConfirmation":"false","Protocol":"email"}}
        self.assertEqual(s.subscriptions(call,"us-east-1",self.topic,self.account),{"confirmed_unfiltered":1,"pending":1,"filtered":0,"other":0})
    def test_pagination_loop_rejected(self):
        with self.assertRaises(ValueError):
            s.pages(lambda *a:{"Subscriptions":[],"NextToken":"repeat"},"us-east-1","sns","list-subscriptions-by-topic","Subscriptions")
