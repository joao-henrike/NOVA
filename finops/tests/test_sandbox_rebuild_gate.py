import datetime as dt
import hashlib
import json
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import sandbox_rebuild_gate as g

class FreshRebuildTests(unittest.TestCase):
    def plan(self):
        return {"complete":True,"applyable":True,"variables":{k:{"value":v} for k,v in
                {"project_name":"cloudstart","environment":"dev","aws_region":"us-east-1","deploy_application":False}.items()},
                "resource_changes":[{"address":x,"mode":"managed","change":{"actions":["create"],"before":None,"after":{}}}
                                    for x in sorted(g.REQUIRED)]}
    def test_create_only(self):
        self.assertEqual(set(g.create_plan(self.plan())),g.REQUIRED)
        for actions in (["delete"],["update"],["delete","create"],["no-op"]):
            p=self.plan()
            p["resource_changes"][0]["change"]["actions"]=actions
            with self.assertRaises(ValueError):g.create_plan(p)
    def test_import_and_existing_state_rejected(self):
        p=self.plan()
        p["resource_changes"][0]["change"]["importing"]={"id":"other"}
        with self.assertRaises(ValueError):g.create_plan(p)
        p=self.plan()
        p["prior_state"]={"values":{"root_module":{"child_modules":[{"resources":[{"mode":"managed"}]}]}}}
        with self.assertRaises(ValueError):g.create_plan(p)
    def test_preflight_scope_and_freshness(self):
        now=dt.datetime.now(dt.timezone.utc)
        p={"schema":2,"phase":"preflight","account":"123456789012","protected_account":"999999999999","region":"us-east-1",
           "commit":"a"*40,"utc":now.isoformat(),"checks":[{"check":x,"status":"PASS"} for x in sorted(g.PREFLIGHT)]}
        p["totals"],p["overall"]=g.summary(p["checks"])
        raw=json.dumps(p).encode()
        h=hashlib.sha256(raw).hexdigest()
        self.assertEqual(g.preflight(raw,h,p["account"],p["protected_account"],p["commit"],now)["preflight_sha256"],h)
        with self.assertRaises(ValueError):g.preflight(raw,h,p["account"],p["protected_account"],p["commit"],now+dt.timedelta(hours=2))
        with self.assertRaises(ValueError):g.preflight(raw,h,p["account"],p["protected_account"],"b"*40,now)
    def test_nonempty_state_rejected(self):
        g.empty_states({"empty":{"version":4,"resources":[]}})
        state={"version":4,"resources":[{"mode":"managed","type":"aws_vpc","name":"this","instances":[{"attributes":{"id":"vpc-example"}}]}]}
        with self.assertRaises(ValueError):g.empty_states({"canonical":state})
