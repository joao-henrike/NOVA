import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import finops_backup as b
import budget_review


class DurableFinopsTests(unittest.TestCase):
    def test_consistent_backup_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)
            source=root/"data.sqlite3"
            db=sqlite3.connect(source)
            source.chmod(0o600)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE meta(key TEXT,value TEXT)")
            db.execute("INSERT INTO meta VALUES('account_scope','123456789012:us-east-1')")
            db.commit()
            out=root/"backup"
            import os
            old=os.umask(0o077)
            try:
                b.backup(source,out,"123456789012","us-east-1")
                b.verify(out,"123456789012","us-east-1")
                with self.assertRaises(FileExistsError): b.backup(source,out,"123456789012","us-east-1")
                with self.assertRaises(ValueError): b.verify(out,"999999999999","us-east-1")
                with (out/"data.sqlite3").open("ab") as f: f.write(b"changed")
                with self.assertRaises(ValueError): b.verify(out,"123456789012","us-east-1")
            finally:
                os.umask(old)
                db.close()

    def test_budget_recipient_pagination_and_scope(self):
        def call(service,op,**kw):
            if op=="describe-budget":
                return {"Budget":{"BudgetLimit":{"Amount":"50","Unit":"USD"},"BudgetType":"COST","TimeUnit":"MONTHLY","CostFilters":{"LinkedAccount":["123456789012"]}}}
            if op=="describe-notifications-for-budget":
                return {"Notifications":[{"NotificationType":n,"ComparisonOperator":"GREATER_THAN","Threshold":80,"ThresholdType":"PERCENTAGE"} for n in ("ACTUAL","FORECASTED")]}
            if op=="describe-subscribers-for-notification":
                return {"Subscribers":[{"Address":"private@example.test"}]} if kw.get("next_token") else {"Subscribers":[],"NextToken":"next"}
            self.fail(op)
        result=budget_review.review(call,"123456789012","dev",50)
        self.assertEqual(result["status"],"PASS")
        self.assertEqual(result["notifications"][0]["recipient_count"],1)
        self.assertNotIn("private@example.test",str(result))
