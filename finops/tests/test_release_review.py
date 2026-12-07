import json
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import release_plan_gate as g
import release_review as r

ACCOUNT="123456789012"
REGION="us-east-1"


class ReleasePlanTests(unittest.TestCase):
    def make(self,binary=b"plan",data=None,account=ACCOUNT,commit="a"*40):
        if data is None:
            data=json.dumps({"resource_changes":[{"mode":"managed","address":"aws_ecs_service.backend","change":{"actions":["update"]}}]}).encode()
        return g.fingerprint(account,REGION,"cloudstart-nova-terraform-state-"+account,"cloudstart/dev/terraform.tfstate",commit,"application",binary,data)

    def test_approval_binds_binary_json_and_scope(self):
        a=self.make()
        self.assertNotEqual(a["approval_sha256"],self.make(binary=b"other")["approval_sha256"])
        self.assertNotEqual(a["approval_sha256"],self.make(account="222222222222")["approval_sha256"])
        self.assertNotEqual(a["approval_sha256"],self.make(commit="b"*40)["approval_sha256"])
        self.assertEqual(a["changes"],[{"address":"aws_ecs_service.backend","actions":["update"]}])

    def test_incomplete_plan_rejected(self):
        with self.assertRaises(ValueError):
            self.make(data=b'{"complete":false,"resource_changes":[]}')

    def test_private_file_rejects_public_or_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/"data"
            p.write_bytes(b"secret")
            p.chmod(0o600)
            self.assertEqual(g.private_file(p),b"secret")
            p.chmod(0o644)
            with self.assertRaises(ValueError):g.private_file(p)
            p.chmod(0o600)
            link=p.with_name("link")
            link.symlink_to(p)
            with self.assertRaises(OSError):g.private_file(link)

    def inputs(self):
        return {**{k:f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:{v}-abc123" for k,v in r.ARN_FIELDS.items()},
                "grafana_admin_password":"synthetic-test-password","frontend_image_tag":"test","backend_image_tag":"test"}

    def test_existing_input_scope(self):
        self.assertEqual(r.validate_inputs(self.inputs(),ACCOUNT,REGION),self.inputs())
        m=self.inputs()
        m["db_runtime_secret_arn"]=m["db_runtime_secret_arn"].replace(ACCOUNT,"999999999999")
        with self.assertRaises(ValueError):r.validate_inputs(m,ACCOUNT,REGION)

    def test_unknown_overrides_and_tls_pair_rejected(self):
        for k,v in (("deploy_application",False),("alb_domain_name","example.test"),("monitoring_readonly_candidate",True)):
            m=self.inputs()
            m[k]=v
            with self.assertRaises(ValueError):r.validate_inputs(m,ACCOUNT,REGION)
