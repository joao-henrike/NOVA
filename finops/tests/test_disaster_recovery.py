import datetime as dt
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import disaster_recovery_review as d
import recovery_drill_review as r


class DRTests(unittest.TestCase):
    def setUp(self):
        self.account="123456789012"
        self.region="us-east-1"
        self.now=dt.datetime(2026,12,1,12,tzinfo=dt.timezone.utc)
        self.db={"DBInstanceIdentifier":"cloudstart-dev-db","DBInstanceArn":"arn:aws:rds:us-east-1:123456789012:db:cloudstart-dev-db",
                 "DbiResourceId":"db-source","Engine":"postgres","StorageEncrypted":True,"PubliclyAccessible":False,
                 "DBInstanceStatus":"available","BackupRetentionPeriod":7,"LatestRestorableTime":"2026-12-01T11:55:00Z"}
        self.snapshot={"DBInstanceIdentifier":"cloudstart-dev-db","DbiResourceId":"db-source","SnapshotType":"manual",
                       "Status":"available","Encrypted":True,"DBSnapshotArn":"arn:aws:rds:us-east-1:123456789012:snapshot:test",
                       "SnapshotCreateTime":"2026-12-01T11:00:00Z"}

    def check(self):
        return d.inspect_db(self.db,[self.snapshot],self.account,self.region,self.now,15,7)

    def test_backup_metadata_not_dr_proof(self):
        result=self.check()
        self.assertEqual(result["status"],"REVIEW_REQUIRED")
        self.assertEqual(result["latest_recovery_point_age_minutes"],5)
        self.assertFalse(result["actual_rpo_verified"])
        self.assertFalse(result["pitr_window_verified"])

    def test_wrong_snapshot_identity(self):
        self.snapshot["DbiResourceId"]="db-old"
        self.assertEqual(self.check()["status"],"BLOCKED")

    def test_stale_recovery_point(self):
        self.db["LatestRestorableTime"]="2026-12-01T11:00:00Z"
        self.assertEqual(self.check()["status"],"BLOCKED")

    def test_public_database_rejected(self):
        self.db["PubliclyAccessible"]=True
        with self.assertRaises(ValueError):self.check()


class DrillTests(unittest.TestCase):
    def manifest(self):
        return {"commit":"a"*40,"protected_account":"111111111111","sandbox_account":"222222222222",
                "source_snapshot_sha256":"b"*64,"restore_evidence_sha256":"c"*64,
                "failure_utc":"2026-11-30T12:00:00Z","restore_started_utc":"2026-11-30T12:05:00Z",
                "service_verified_utc":"2026-11-30T12:30:00Z","recovered_data_utc":"2026-11-30T11:55:00Z",
                "rto_minutes":60,"rpo_minutes":15,"invariants":dict.fromkeys(("schema","synthetic_data","application_health","grafana_history","source_unchanged"),True)}

    def test_reported_objectives_not_attested(self):
        result=r.validate(self.manifest())
        self.assertEqual(result["reported_rto_minutes"],30)
        self.assertEqual(result["reported_rpo_minutes"],5)
        self.assertFalse(result["production_approved"])

    def test_failed_objective_and_invalid_scope(self):
        m=self.manifest()
        m["rto_minutes"]=20
        self.assertEqual(r.validate(m)["status"],"FAILED_OBJECTIVES")
        m["sandbox_account"]=m["protected_account"]
        with self.assertRaises(ValueError):r.validate(m)

    def test_invalid_chronology(self):
        m=self.manifest()
        m["recovered_data_utc"]="2026-11-30T13:00:00Z"
        with self.assertRaises(ValueError):r.validate(m)
