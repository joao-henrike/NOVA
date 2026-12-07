import copy
import json
import pathlib
import sys
import tempfile
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import ops_plan_guard as g
import ops_capacity as c


def resource(address,actions,before=None,after=None,unknown=None):
    return {"address":address,"mode":"managed","change":{"actions":actions,"before":before,"after":after,"after_unknown":unknown or {}}}


class OpsGuardTests(unittest.TestCase):
    def test_network_and_alarm(self):
        rows=[resource("aws_lb.this[0]",["delete"]),resource("aws_cloudwatch_metric_alarm.grafana_no_healthy_target[0]",["delete"])]
        self.assertEqual(g.check("shutdown",{"resource_changes":rows}),[])
        self.assertEqual(len(g.check("resume",{"resource_changes":rows})),2)

    def test_fixed_network_phase_rejects_service_and_delete(self):
        row=resource("aws_lb.this[0]",["create"])
        self.assertEqual(g.check("resume-network",{"complete":False,"resource_changes":[row]}),[])
        self.assertTrue(g.check("resume-services",{"resource_changes":[row]}))
        row["change"]["actions"]=["delete"]
        self.assertTrue(g.check("resume-network",{"resource_changes":[row]}))
        row=resource("aws_ecs_service.monitoring",["update"],{}, {})
        self.assertTrue(g.check("resume-network",{"resource_changes":[row]}))

    def test_route_update_only(self):
        before={"vpc_id":"vpc-test","route":[]}
        after={"vpc_id":"vpc-test","route":[{"cidr_block":"0.0.0.0/0","nat_gateway_id":"nat-test"}]}
        row=resource('aws_route_table.private_app["us-east-1a"]',["update"],before,after)
        self.assertEqual(g.check("resume-network",{"resource_changes":[row]}),[])
        row["change"]["after"]["vpc_id"]="vpc-other"
        self.assertTrue(g.check("resume-network",{"resource_changes":[row]}))

    def test_deferred_and_duplicate_plan_rejected(self):
        row=resource("aws_lb.this[0]",["create"])
        with self.assertRaises(ValueError):
            g.check("resume-network",{"deferred_changes":[{}],"resource_changes":[row]})
        with self.assertRaises(ValueError):
            g.check("resume-network",{"resource_changes":[row,row]})

    def test_unrelated_mutation(self):
        rows=[resource("aws_db_instance.this",["update"]),resource("aws_ecs_service.frontend",["update"],{"desired_count":2},{"desired_count":0})]
        self.assertEqual(len(g.check("shutdown",{"resource_changes":rows})),2)

    def test_unknown_service_attribute_rejected(self):
        row=resource("aws_ecs_service.backend",["update"],{"load_balancer":[]},{"load_balancer":[]},{"task_definition":True})
        self.assertTrue(g.check("resume",{"resource_changes":[row]}))

    def test_monitoring_revision_only_dynamic_values(self):
        def td(alb,image="same"):
            return {"family":"cloudstart-dev-monitoring","container_definitions":json.dumps([
                {"name":"grafana","image":image},{"name":"monitoring-bootstrap","environment":[
                    {"name":"NOVA_RESOURCE_VARS","value":json.dumps({"alb":alb,"vpc":"fixed"})}]}])}
        row=resource("aws_ecs_task_definition.monitoring",["delete","create"],td("old"),td(""))
        self.assertEqual(g.check("shutdown",{"resource_changes":[row]}),[])
        row["change"]["after"]=td("","changed")
        self.assertTrue(g.check("shutdown",{"resource_changes":[row]}))
        row["change"]["after"]=td("")
        row["change"]["after_unknown"]={"container_definitions":True}
        self.assertTrue(g.check("resume",{"resource_changes":[row]}))


class CapacityTests(unittest.TestCase):
    def fixture(self):
        p={"account":"123456789012","region":"us-east-1","services":{}}
        for component in c.COMPONENTS:
            r={"desired":1 if component=="monitoring" else 3,"revision":f"arn:aws:ecs:us-east-1:123456789012:task-definition/cloudstart-dev-{component}:2"}
            if component!="monitoring":
                r.update(minimum=2,maximum=6,suspended=dict.fromkeys(c.FLAGS,False))
            p["services"][component]=r
        return p

    def test_snapshot_and_tamper(self):
        p=self.fixture()
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/"capacity.json"
            c.save(path,p)
            self.assertEqual(c.load(path,p["account"],p["region"]),p)
            with self.assertRaises(FileExistsError): c.save(path,p)
            e=json.loads(path.read_text());e["payload"]["services"]["frontend"]["desired"]=4
            path.write_text(json.dumps(e))
            with self.assertRaises(ValueError):c.load(path,p["account"],p["region"])

    def test_capacity_and_revision(self):
        p=self.fixture()
        q=copy.deepcopy(p)
        q["services"]["frontend"]["desired"]=4
        self.assertTrue(c.check(p,q))
        q["services"]["frontend"]["revision"]+="1"
        with self.assertRaises(ValueError):c.check(p,q)

    def test_resume_requires_zero_and_suspended_scaling(self):
        p=self.fixture()
        q=copy.deepcopy(p)
        for component,r in q["services"].items():
            r["desired"]=0
            if component!="monitoring":
                r["minimum"]=0
                r["suspended"]=dict.fromkeys(c.FLAGS,True)
        self.assertTrue(c.assert_stopped(p,q))
        q["services"]["frontend"]["desired"]=1
        with self.assertRaises(ValueError):c.assert_stopped(p,q)

    def test_singleton(self):
        p=self.fixture()
        p["services"]["monitoring"]["desired"]=2
        with self.assertRaises(ValueError):c.validate(p,p["account"],p["region"])
