import copy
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
        b["lineage"]="other"
        self.assertNotEqual(n.normalized(a),n.normalized(b))
