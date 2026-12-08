"""FinOps offline contracts, without any AWS access."""
import datetime as dt
import json
import importlib.util
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

FILE=Path(__file__).resolve().parents[1]/"finops.py"
spec=importlib.util.spec_from_file_location("nova_finops",FILE)
f=importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)

class FinopsTests(unittest.TestCase):
    def test_collection_summary_does_not_expose_resource_details(self):
        sensitive = "private-resource-identifier-123456789012"
        sample = {
            "timestamp_utc": "2026-12-08T23:00:00Z",
            "billing_status": "refreshed",
            "resources": {
                "services": {"backend": {"task_arn": sensitive}},
                "rds": [{"name": sensitive, "endpoint": "db.private.example"}],
                "nat": [{"id": sensitive}],
            },
            "recent_log_errors": {"/ecs/private-service-name": {"at_least": 2}},
            "errors": ["AWS operation failed for " + sensitive],
        }
        rendered = json.dumps(f.collection_summary(sample))
        self.assertNotIn(sensitive, rendered)
        self.assertNotIn("db.private.example", rendered)
        self.assertNotIn("private-service-name", rendered)
        self.assertNotIn("AWS operation failed", rendered)
        self.assertIn('"billing_status": "refreshed"', rendered)
        self.assertIn('"services_observed": 1', rendered)
        self.assertIn('"rds_instances_observed": 1', rendered)
        self.assertIn('"nat_gateways_observed": 1', rendered)
        self.assertIn('"error_count": 1', rendered)

    def test_account_guard(self):
        with patch.object(f,"aws",return_value={"Account":"000000000000"}):
            with self.assertRaisesRegex(RuntimeError,"Wrong AWS account"): f.guard()
        with patch.object(f,"aws",return_value={"Account":f.ACCOUNT}):
            f.guard()

    def test_billing_both_scopes_and_next_page_token(self):
        calls=[]
        def fake(service,op,**kw):
            self.assertEqual((service,op),("ce","get-cost-and-usage"))
            calls.append(kw)
            record={"TimePeriod":{"Start":f.now().date().isoformat()},"Estimated":True,
              "Groups":[{"Keys":["Amazon RDS"],"Metrics":{"UnblendedCost":{"Amount":"1.25","Unit":"USD"}}}]}
            if len(calls)==1:return {"ResultsByTime":[record],"NextPageToken":"next"}
            if len(calls)==2:return {"ResultsByTime":[]}
            return {"ResultsByTime":[record]}
        with patch.object(f,"aws",side_effect=fake):
            rows=f.billing(2)
        self.assertEqual({r[1] for r in rows},{"account","project_tagged"})
        self.assertEqual(len(rows),2)
        self.assertEqual(calls[1]["next_page_token"],"next")
        self.assertEqual(calls[0]["filter"]["Dimensions"]["Values"],[f.ACCOUNT])
        self.assertEqual(calls[2]["filter"]["And"][0],calls[0]["filter"])

    def test_cost_report_and_sqlite(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            day=f.now().date().isoformat()
            with db:
                db.execute("INSERT INTO cost VALUES (?,?,?,?,?)",(day,"account","AWS ECS",12.5,1))
                db.execute("INSERT INTO cost VALUES (?,?,?,?,?)",(day,"project_tagged","AWS ECS",3.4,1))
            summary=f.report(db)
            self.assertEqual(summary["account_billed_usd"],12.5)
            self.assertEqual(summary["project_tagged_billed_usd"],3.4)
            self.assertIsNone(summary["month_forecast_usd"])
            self.assertEqual(len(f.history(db)["daily_costs"]),2)
            db.close()

    def test_hourly_billing_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            with db:
                db.execute("INSERT INTO meta VALUES (?,?)",("billing_at",f.iso(f.now())))
                db.execute("INSERT INTO meta VALUES (?,?)",("billing_days","30"))
                db.execute("INSERT INTO meta VALUES (?,?)",("billing_scope_version",f.BILLING_SCOPE_VERSION))
            with patch.object(f,"billing") as query:
                self.assertEqual(f.refresh_billing(db,30),"cached")
                query.assert_not_called()

    def test_empty_refresh_keeps_history(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            with db:
                db.execute("INSERT INTO cost VALUES (?,?,?,?,?)",(f.now().date().isoformat(),"account","ECS",2,1))
            with patch.object(f,"billing",return_value=[]):
                with self.assertRaises(RuntimeError): f.refresh_billing(db,30,True)
            self.assertEqual(f.report(db)["account_billed_usd"],2)
            db.close()

    def test_partial_scope_preserves_history(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            day=f.now().date().isoformat()
            with db:
                db.execute("INSERT INTO cost VALUES (?,?,?,?,?)",(day,"account","ECS",2,1))
            with patch.object(f,"billing",return_value=[(day,"account","ECS",4,1)]):
                with self.assertRaises(RuntimeError): f.refresh_billing(db,30,True)
            self.assertEqual(f.report(db)["account_billed_usd"],2)
            db.close()

    def test_scoped_refresh_archives_unverified_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            day=f.now().date().isoformat()
            with db:
                db.execute("INSERT INTO cost VALUES (?,?,?,?,?)",(day,"account","ECS",999,1))
            rows=[(day,"account","ECS",2,1),(day,"project_tagged","ECS",1,1)]
            with patch.object(f,"billing",return_value=rows):
                self.assertEqual(f.refresh_billing(db,30,True),"partial")
            self.assertEqual(f.report(db)["account_billed_usd"],2)
            self.assertEqual(db.execute("SELECT usd FROM cost_legacy_unverified").fetchone()[0],999)
            self.assertTrue(f.report(db)["billing_scope_verified"])
            db.close()

    def test_forecast_current_month_only(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            with db:
                db.executemany("INSERT INTO cost VALUES (?,?,?,?,?)",[
                    ("2026-11-30","project_tagged","ECS",999,1),
                    ("2026-12-01","project_tagged","ECS",2,1),
                    ("2026-12-02","project_tagged","ECS",2,1)])
            with patch.object(f,"now",return_value=dt.datetime(2026,12,3,tzinfo=dt.timezone.utc)):
                summary=f.report(db,1)
                self.assertEqual(summary["completed_day_average_usd"],2)
                self.assertEqual(summary["month_forecast_usd"],62)
            db.close()

    def test_official_pricing_visible_in_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            data={"source":"AWS Price List Query API","scenarios":{"current":{"is_complete":False}}}
            with db:
                db.execute("INSERT INTO pricing_snapshots(at,payload) VALUES(?,?)",
                           (f.iso(f.now()), f.json.dumps(data)))
            self.assertEqual(f.report(db)["official_pricing"]["source"],data["source"])
            db.close()

    def test_missing_billing_is_not_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            summary=f.report(db)
            self.assertIsNone(summary["account_billed_usd"])
            self.assertIsNone(summary["project_tagged_billed_usd"])
            self.assertIsNone(summary["forecast_exceeds_budget"])
            db.close()

    def test_account_scoped_database(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            f.bind_account(db, "111111111111", "us-east-1")
            f.bind_account(db, "111111111111", "us-east-1")
            with self.assertRaisesRegex(RuntimeError, "another or unverified account"):
                f.bind_account(db, "222222222222", "us-east-1")
            db.close()

    def test_unverified_history_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            db=f.storage(Path(temp)/"history.sqlite3")
            with db:
                db.execute("INSERT INTO meta VALUES (?,?)", ("billing_at", f.iso(f.now())))
            with self.assertRaisesRegex(RuntimeError, "unverified"):
                f.bind_account(db)
            db.close()

    def test_no_metric_points_not_zero(self):
        with patch.object(f,"aws",return_value={"Datapoints":[]}):
            self.assertIsNone(f.metric("AWS/ECS","CPUUtilization",{}))

if __name__=="__main__": unittest.main()
