import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("cutover", ROOT / "scripts/monitoring_split_cutover_review.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
ACCOUNT = "123456789012"
PROTECTED = "210987654321"
REGION = "us-east-1"
CLUSTER = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{c.CLUSTER}"
TD = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{c.LEGACY}:1"
TASK = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task/{c.CLUSTER}/abc"


class CutoverTests(unittest.TestCase):
    def fake(self, count=0, last="STOPPED", desired="STOPPED", failures=False, changed=False):
        calls = []
        def call(region, *args):
            calls.append(args)
            if args[:2] == ("sts", "get-caller-identity"):
                return {"Account": ACCOUNT}
            if args[:2] == ("ecs", "describe-services"):
                revision = TD.replace(":1", ":2") if changed and calls.count(args) > 1 else TD
                counts = {"desiredCount": count, "runningCount": count, "pendingCount": 0}
                return {"services": [{"clusterArn": CLUSTER, "serviceName": c.LEGACY,
                    "status": "ACTIVE", "taskDefinition": revision, **counts,
                    "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED",
                        "taskDefinition": revision, "id": "deploy", **counts}]}]}
            if args[:2] == ("ecs", "list-tasks"):
                return {"taskArns": [TASK] if args[-1] == desired else []}
            if args[:2] == ("ecs", "describe-tasks"):
                return {"failures": [{"arn": TASK}] if failures else [], "tasks": [{
                    "taskArn": TASK, "clusterArn": CLUSTER, "taskDefinitionArn": TD,
                    "lastStatus": last, "desiredStatus": desired}]}
            raise AssertionError(args)
        return call

    def test_quiescent_is_review_only(self):
        result = c.review(ACCOUNT, PROTECTED, REGION, self.fake())
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertFalse(result["cutover_authorized"])
        self.assertFalse(result["distributed_lock_held"])

    def test_active_or_stopping_fails(self):
        for fake in (self.fake(count=1), self.fake(last="STOPPING"), self.fake(last="PENDING", desired="RUNNING")):
            with self.assertRaises(ValueError):
                c.review(ACCOUNT, PROTECTED, REGION, fake)

    def test_inventory_failure_or_change_fails(self):
        for fake in (self.fake(failures=True), self.fake(changed=True)):
            with self.assertRaises(ValueError):
                c.review(ACCOUNT, PROTECTED, REGION, fake)

    def test_protected_account_fails_before_calls(self):
        with self.assertRaises(ValueError):
            c.review(ACCOUNT, ACCOUNT, REGION, lambda *args: self.fail("unexpected AWS call"))
