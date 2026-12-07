import hashlib
import json
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import rds_restore_cleanup as c

class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.a=SimpleNamespace(account="123456789012",target="nova-restore-test",resource_id="db-TEST",stage="delete",approve=None,confirm=None)
        self.p={"region":"us-east-1","account":self.a.account,"target":self.a.target,"resource_id":self.a.resource_id,
                "stage":"delete","final_snapshot":"nova-restore-test-final","request":["rds","delete-db-instance","--no-skip-final-snapshot"]}
    def test_receipt_scope(self):
        raw=json.dumps({"account":self.a.account,"target":self.a.target,"resource_id":self.a.resource_id,
                        "status":"SYNTHETIC_FIXTURE_VERIFIED","fixture_schema_verified":True,
                        "fixture_data_verified":True,"rows":3,"sha256":"a"*64}).encode()
        h=hashlib.sha256(raw).hexdigest()
        self.assertEqual(c.receipt(raw,h,self.a)["rows"],3)
        with self.assertRaises(ValueError):c.receipt(raw,"b"*64,self.a)
        self.a.resource_id="db-other"
        with self.assertRaises(ValueError):c.receipt(raw,h,self.a)
    def test_preview_and_wrong_approval_never_mutate(self):
        with patch.object(c,"preview",return_value=self.p),patch.object(c,"aws") as call:
            self.assertEqual(c.execute(self.a,call)["status"],"PREVIEW_ONLY")
            self.a.approve=c.fingerprint(self.p)
            with self.assertRaises(ValueError):c.execute(self.a,call)
            call.assert_not_called()
    def test_changed_plan_never_mutates(self):
        self.a.approve=c.fingerprint(self.p)
        self.a.confirm="CLEANUP DELETE 123456789012 nova-restore-test"
        with patch.object(c,"preview",side_effect=[self.p,{**self.p,"final_snapshot":"other"}]),patch.object(c,"aws") as call:
            with self.assertRaises(ValueError):c.execute(self.a,call)
            call.assert_not_called()
    def test_exact_request_is_not_completion(self):
        self.a.approve=c.fingerprint(self.p)
        self.a.confirm="CLEANUP DELETE 123456789012 nova-restore-test"
        with patch.object(c,"preview",return_value=self.p),patch.object(c,"aws") as call:
            call.return_value={"DBInstance":{"DBInstanceIdentifier":self.a.target,"DbiResourceId":self.a.resource_id,"DBInstanceStatus":"deleting"}}
            result=c.execute(self.a,call)
            self.assertFalse(result["cleanup_complete"])
            call.assert_called_once_with("us-east-1",*self.p["request"])
