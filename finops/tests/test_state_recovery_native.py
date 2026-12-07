import copy
import json
import os
import shutil
import tempfile
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import state_recovery_native as n


class NativeStateTests(unittest.TestCase):
    def state(self):
        return {"version":4,"serial":1,"lineage":"synthetic","terraform_version":"1.16.4","outputs":{},
                "resources":[{"mode":"managed","type":"aws_lb","name":"example","provider":"provider.aws",
                              "instances":[{"schema_version":0,"attributes":{"id":"synthetic"}}]}]}

    def test_only_explicit_removal(self):
        a=self.state()
        b=copy.deepcopy(a)
        b["resources"]=[]
        self.assertEqual(n.selected_addresses(a,b),["aws_lb.example"])
        with self.assertRaises(ValueError):n.selected_addresses(b,a)

    def test_retained_payload_rejected(self):
        a=self.state()
        b=copy.deepcopy(a)
        b["resources"][0]["instances"][0]["attributes"]["id"]="other"
        with self.assertRaises(ValueError):n.selected_addresses(a,b)

    def test_normalized_keeps_lineage_and_data(self):
        a=self.state()
        b=copy.deepcopy(a)
        b["serial"]=2
        b["terraform_version"]="1.16.5"
        self.assertEqual(n.normalized(a),n.normalized(b))
        b["check_results"]=None
        self.assertEqual(n.normalized(a),n.normalized(b))
        b["check_results"]=[{"status":"fail"}]
        self.assertNotEqual(n.normalized(a),n.normalized(b))
        b.pop("check_results")
        b["lineage"]="other"
        self.assertNotEqual(n.normalized(a),n.normalized(b))

    def test_native_synthetic_removal(self):
        binary=shutil.which("terraform")
        if not binary:
            if os.getenv("NOVA_NATIVE_TEST_REQUIRED")=="1":
                self.fail("Terraform required for native integration test")
            self.skipTest("Terraform unavailable in offline runner")
        a=self.state()
        a["resources"][0]["provider"]='provider["registry.terraform.io/hashicorp/aws"]'
        a["resources"][0]["instances"][0]["sensitive_attributes"]=[]
        b=copy.deepcopy(a)
        b["resources"]=[]
        b["serial"]=2
        with tempfile.TemporaryDirectory() as temp:
            result=n.native_check(str(pathlib.Path(binary).resolve()),pathlib.Path(temp),json.dumps(a).encode(),json.dumps(b).encode())
        self.assertTrue(result["semantic_match"])
        self.assertEqual(result["removed_count"],1)
