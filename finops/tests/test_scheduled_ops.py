import datetime as dt
import importlib.util
import json
import pathlib
import tempfile
import unittest

spec=importlib.util.spec_from_file_location("scheduled",pathlib.Path(__file__).resolve().parents[2]/"ops/systemd/ops-scheduled.py")
s=importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)

class ScheduledTests(unittest.TestCase):
    def config(self,root):
        return {"account":"123456789012","commit":"a"*40,"repository":str(root/"repo"),
                "account_config":str(root/"account.env"),"data_directory":str(root/"data"),
                "backup_directory":str(root/"backups"),"evidence_directory":str(root/"evidence"),
                "alb":"example.us-east-1.elb.amazonaws.com","domain":None,"max_backups":2}
    def test_config_rejects_unknown_and_invalid_scope(self):
        with tempfile.TemporaryDirectory() as d:
            c=self.config(pathlib.Path(d))
            self.assertEqual(s.parse_config(json.dumps(c)),c)
            c["password"]="not-allowed"
            with self.assertRaises(ValueError):s.parse_config(json.dumps(c))
    def test_metadata_account_scope(self):
        raw=b"EXPECTED_AWS_ACCOUNT_ID=123456789012\nAWS_REGION=us-east-1\nTF_STATE_BUCKET=cloudstart-nova-terraform-state-123456789012\nTF_STATE_KEY=cloudstart/dev/terraform.tfstate\n"
        s.metadata(raw,"123456789012")
        with self.assertRaises(ValueError):s.metadata(raw,"999999999999")
    def test_backup_ceiling_no_deletion(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)
            now=dt.datetime.now(dt.timezone.utc)
            (root/"existing").mkdir()
            self.assertTrue(s.backup_path(root,2,now).name.startswith("backup-"))
            with self.assertRaises(ValueError):s.backup_path(root,1,now)
            self.assertTrue((root/"existing").exists())
    def test_private_and_atomic_latest(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)
            self.assertEqual(s.owned_directory(root),root)
            s.write_latest(root,"probe",{"status":"FAIL"})
            s.write_latest(root,"probe",{"status":"PASS"})
            self.assertEqual(json.loads((root/"probe-latest.json").read_text())["status"],"PASS")
            f=root/"public"
            f.write_text("test")
            f.chmod(0o644)
            with self.assertRaises(ValueError):s.private_file(f)
