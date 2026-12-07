import copy
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import rotation_readiness as r


class RotationReadinessTests(unittest.TestCase):
    def setUp(self):
        self.account="123456789012"
        self.region="us-east-1"
        self.arns={n:f"arn:aws:secretsmanager:{self.region}:{self.account}:secret:{n}-abc123" for n in r.SCOPE}

    def definition(self):
        return {"family":"cloudstart-dev-monitoring","status":"ACTIVE",
                "taskDefinitionArn":f"arn:aws:ecs:{self.region}:{self.account}:task-definition/cloudstart-dev-monitoring:2",
                "containerDefinitions":[{"name":c,"secrets":[{"name":k,"valueFrom":self.arns[n]+":"+f+"::"}
                    for k,(n,f) in r.EXPECTED[c].items()]} for c in r.FAMILIES["monitoring"]]}

    def test_exact_fields_and_consumers(self):
        td=self.definition()
        self.assertEqual(len(r.verify_definition(td,"monitoring",self.account,self.region,self.arns)),5)

    def test_pinned_or_shadowed_binding_rejected(self):
        td=self.definition()
        td["containerDefinitions"][0]["secrets"][0]["valueFrom"]+="old-version"
        with self.assertRaises(ValueError):
            r.verify_definition(td,"monitoring",self.account,self.region,self.arns)
        td=self.definition()
        td["containerDefinitions"][0]["environment"]=[{"name":"GF_SECURITY_ADMIN_PASSWORD","value":"dummy"}]
        with self.assertRaises(ValueError):
            r.verify_definition(td,"monitoring",self.account,self.region,self.arns)

    def test_optional_independent_zabbix_binding(self):
        td=self.definition()
        container=next(c for c in td["containerDefinitions"] if c["name"]=="monitoring-bootstrap")
        container["secrets"].append({"name":"ZABBIX_PASSWORD","valueFrom":self.arns[r.GRAFANA]+":zabbix_password::"})
        self.assertEqual(len(r.verify_definition(td,"monitoring",self.account,self.region,self.arns)),6)
        container["environment"]=[{"name":"ZABBIX_PASSWORD","value":"dummy"}]
        with self.assertRaises(ValueError):
            r.verify_definition(td,"monitoring",self.account,self.region,self.arns)

    def test_signature_never_returns_version_id(self):
        name=r.GRAFANA
        meta={"Name":name,"ARN":self.arns[name],"VersionIdsToStages":{"synthetic-version":["AWSCURRENT"]}}
        result=r.signature(meta,self.account,self.region,name)
        self.assertNotIn("synthetic-version",str(result))
        self.assertEqual(len(result["current_fingerprint"]),64)
        meta["VersionIdsToStages"]["pending"]=["AWSPENDING"]
        with self.assertRaises(ValueError):
            r.signature(meta,self.account,self.region,name)

    def test_external_rotation_blocks(self):
        name=r.RUNTIME
        meta={"Name":name,"ARN":self.arns[name],"VersionIdsToStages":{"current":["AWSCURRENT"]},"RotationEnabled":True}
        with self.assertRaises(ValueError):
            r.signature(meta,self.account,self.region,name)

    def test_legacy_mutation_paths_disabled(self):
        root=pathlib.Path(__file__).resolve().parents[2]
        for name in ("recover-monitoring-auth.sh","nova-monitoring-recovery.py"):
            text=(root/"scripts"/name).read_text()
            for api in ("put-secret-value","update-service","register-task-definition","run-task"):
                self.assertNotIn(api,text)
