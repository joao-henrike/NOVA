import copy
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import state_recovery_local as r


class LocalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.account = "123456789012"
        self.key = r.inventory.LEGACY[0]
        self.address = "aws_lb.this"
        resource = {"mode": "managed", "type": "aws_lb", "name": "this",
                    "provider": "provider.aws", "instances": [{"schema_version": 0,
                        "attributes": {"id": "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/nova/example"}}]}
        self.state = {"version": 4, "serial": 7, "lineage": "canonical", "outputs": {}, "resources": [resource]}
        legacy = copy.deepcopy(self.state)
        legacy["lineage"] = "legacy"
        self.originals = {r.inventory.CANONICAL: r.encode(self.state), self.key: r.encode(legacy)}
        self.review = {"canonical_vpc_present": True, "legacy_instances": [
            {"state": self.key, "address": self.address, "type": "aws_lb",
             "status": "DUPLICATE_CANONICAL_REFERENCE", "canonical_references": [self.address]}]}
        self.ops = [{"state": self.key, "address": self.address, "canonical_address": self.address}]

    def test_only_legacy_modified(self):
        candidate = r.candidate_states(self.originals, self.review, self.ops)
        self.assertEqual(candidate[r.inventory.CANONICAL], self.originals[r.inventory.CANONICAL])
        changed = json.loads(candidate[self.key])
        self.assertEqual(changed["serial"], 8)
        self.assertEqual(changed["lineage"], "legacy")
        self.assertEqual(changed["resources"], [])

    def test_unselected_empty_resource_preserved(self):
        legacy = json.loads(self.originals[self.key])
        empty = {"mode": "managed", "type": "aws_lb", "name": "unrelated",
                 "provider": "provider.aws", "instances": []}
        legacy["resources"].append(empty)
        self.originals[self.key] = r.encode(legacy)
        result = json.loads(r.candidate_states(self.originals, self.review, self.ops)[self.key])
        self.assertEqual(result["resources"], [empty])

    def test_unverified_or_ambiguous_rejected(self):
        for status in ("LIVE_LEGACY_ONLY", "IDENTITY_MISMATCH", "FOREIGN_VPC"):
            self.review["legacy_instances"][0]["status"] = status
            with self.assertRaises(ValueError):
                r.candidate_states(self.originals, self.review, self.ops)

    def test_payload_mismatch_rejected(self):
        legacy = json.loads(self.originals[self.key])
        legacy["resources"][0]["instances"][0]["attributes"]["other"] = "different"
        self.originals[self.key] = r.encode(legacy)
        with self.assertRaises(ValueError):
            r.candidate_states(self.originals, self.review, self.ops)

    def test_dependency_and_output_rejected(self):
        legacy = json.loads(self.originals[self.key])
        legacy["resources"].append({"mode": "data", "type": "aws_lb", "name": "lookup",
            "instances": [{"dependencies": [self.address], "attributes": {}}]})
        self.originals[self.key] = r.encode(legacy)
        with self.assertRaises(ValueError):
            r.candidate_states(self.originals, self.review, self.ops)
        legacy["resources"].pop()
        legacy["outputs"] = {"opaque": {"value": "example"}}
        self.originals[self.key] = r.encode(legacy)
        with self.assertRaises(ValueError):
            r.candidate_states(self.originals, self.review, self.ops)

    def test_prepare_verify_rollback_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            entries = []
            for i, key in enumerate(r.KEYS):
                if key not in self.originals:
                    entries.append({"key": key, "present": False})
                    continue
                raw = self.originals[key]
                name = f"state-{i}.json"
                r.write_private(backup, name, raw)
                state = json.loads(raw)
                entries.append({"key": key, "present": True, "version": "pinned", "file": name,
                                "sha256": r.digest(raw), "serial": state["serial"], "lineage": state["lineage"]})
            m = r.encode({"account": self.account, "region": "us-east-1",
                          "bucket": "cloudstart-nova-terraform-state-" + self.account, "states": entries})
            review = r.encode(self.review)
            r.write_private(backup, "manifest.json", m)
            r.write_private(backup, "review.json", review)
            tx = root / "tx"
            result = r.prepare(backup, tx, self.account, r.digest(m), r.digest(review), self.ops)
            h = result["transaction_sha256"]
            r.verify(tx, h, self.account)
            restored = root / "restored"
            r.rollback(tx, restored, h, self.account)
            self.assertEqual((restored / "state-1.json").read_bytes(), self.originals[self.key])
            with self.assertRaises(FileExistsError):
                r.prepare(backup, tx, self.account, r.digest(m), r.digest(review), self.ops)
            (tx / "candidate-1.json").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                r.verify(tx, h, self.account)

    def test_missing_completion_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            raw = r.encode({"account": self.account})
            r.write_private(root, "transaction.json", raw)
            with self.assertRaises(FileNotFoundError):
                r.verify(root, r.digest(raw), self.account)
