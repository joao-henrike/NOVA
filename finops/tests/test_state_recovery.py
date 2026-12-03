import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import nova_state_recovery as r


def state(*resources):
    return {"version": 4, "serial": 1, "lineage": "fixture", "resources": list(resources)}


def item(kind, address_name, **attrs):
    return {"mode": "managed", "type": kind, "name": address_name, "instances": [{"attributes": attrs}]}


class RecoveryTests(unittest.TestCase):
    def test_no_legacy(self):
        self.assertEqual(r.plan({}, lambda *_: None)["status"], "NO_LEGACY_INSTANCES")

    def test_duplicate_and_foreign(self):
        vpc = item("aws_vpc", "this", id="vpc-main")
        tg = item("aws_lb_target_group", "backend", id="arn:tg", name="tg")
        states = {r.CANONICAL: state(vpc, tg), r.LEGACY[0]: state(tg), r.LEGACY[1]: state(tg)}
        result = r.plan(states, lambda *_: {"id": "arn:tg", "vpc": "vpc-main"})
        self.assertEqual(len(result["cross_state_references"]), 1)
        self.assertEqual(len(result["legacy_instances"]), 2)
        self.assertTrue(all(x["status"] == "DUPLICATE_CANONICAL_REFERENCE" for x in result["legacy_instances"]))
        result = r.plan(states, lambda *_: {"id": "arn:tg", "vpc": "vpc-old"})
        self.assertEqual(result["legacy_instances"][0]["status"], "FOREIGN_VPC")

    def test_unknown_and_stale_block(self):
        legacy = state(item("aws_nat_gateway", "this", id="nat-old"),
                       item("aws_lb", "this", id="arn:old", name="alb"))
        result = r.plan({r.LEGACY[0]: legacy}, lambda *_: None)
        self.assertEqual({x["status"] for x in result["legacy_instances"]},
                         {"NAME_NOT_FOUND_REVIEW", "UNVERIFIED_TYPE_OR_NAME"})
        self.assertEqual(result["execution"], "DISABLED")

    def test_recreated_database(self):
        legacy = state(item("aws_db_instance", "this", id="db-old", identifier="db"))
        result = r.plan({r.LEGACY[0]: legacy}, lambda *_: {"id": "db-new"})
        self.assertEqual(result["legacy_instances"][0]["status"], "IDENTITY_MISMATCH")

    def test_deposed_rejected(self):
        x = item("aws_vpc", "this", id="vpc-old")
        x["instances"][0]["deposed"] = "deadbeef"
        with self.assertRaises(r.Blocked):
            r.plan({r.LEGACY[0]: state(x)}, lambda *_: None)

    def test_backup_and_change_detection(self):
        raw = json.dumps(state()).encode()
        version = ["version1"]
        locked = [False]
        def fake(region, service, action, *args, missing=False):
            if action == "get-bucket-versioning":
                return {"Status": "Enabled"}
            key = args[args.index("--key") + 1]
            if key.endswith(".tflock"):
                return {} if locked[0] else None
            if key != r.CANONICAL:
                return None
            if action == "head-object":
                return {"VersionId": version[0], "ETag": "etag", "ContentLength": len(raw)}
            if action == "get-object":
                pathlib.Path(args[-1]).write_bytes(raw)
                return {"VersionId": version[0]}
            raise AssertionError(action)
        with tempfile.TemporaryDirectory() as d:
            states, manifest = r.snapshot("us-east-1", "bucket", "123456789012", pathlib.Path(d), fake)
            self.assertIn(r.CANONICAL, states)
            self.assertEqual(len(manifest[0]["sha256"]), 64)
            self.assertEqual((pathlib.Path(d) / "state-0.json").stat().st_mode & 0o777, 0o600)
            version[0] = "version2"
            with self.assertRaises(r.Blocked):
                r.verify_unchanged("us-east-1", "bucket", "123456789012", manifest, fake)
            locked[0] = True
            with self.assertRaises(r.Blocked):
                r.snapshot("us-east-1", "bucket", "123456789012", pathlib.Path(d), fake)

    def test_unversioned_bucket_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(r.Blocked):
                r.snapshot("us-east-1", "bucket", "123456789012", pathlib.Path(d), lambda *a, **k: {})
