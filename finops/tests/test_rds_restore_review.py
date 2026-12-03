import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import rds_restore_review as r


class RestoreReviewTests(unittest.TestCase):
    def setUp(self):
        self.tags = [{"Key": "Project", "Value": "NOVA"}, {"Key": "Environment", "Value": "restore-sandbox"}]
        self.snapshot = dict(DBSnapshotArn="arn:aws:rds:us-east-1:123456789012:snapshot:test",
                             Status="available", SnapshotType="manual", Encrypted=True,
                             DBInstanceIdentifier="cloudstart-dev-db", Engine="postgres",
                             EngineVersion="16", VpcId="vpc-source")
        self.subnet = dict(SubnetGroupStatus="Complete", VpcId="vpc-sandbox", DBSubnetGroupName="sandbox")
        self.group = dict(VpcId="vpc-sandbox", GroupId="sg-test", Tags=self.tags, IpPermissions=[])
        self.vpc = dict(VpcId="vpc-sandbox", Tags=self.tags)

    def review(self, target="nova-restore-test", live=None):
        return r.validate(self.snapshot, self.subnet, self.group, self.vpc, "123456789012",
                          "us-east-1", target, live or {"vpc-main"})

    def test_isolated_review(self):
        self.assertEqual(self.review()["execution"], "NOT_IMPLEMENTED")
        self.assertFalse(self.review()["publicly_accessible"])

    def test_production_name_rejected(self):
        with self.assertRaises(ValueError):
            self.review("cloudstart-dev-db")

    def test_live_vpc_rejected(self):
        with self.assertRaises(ValueError):
            self.review(live={"vpc-sandbox"})

    def test_open_ingress_rejected(self):
        self.group["IpPermissions"] = [{"IpProtocol": "-1"}]
        with self.assertRaises(ValueError):
            self.review()

    def test_unencrypted_snapshot_rejected(self):
        self.snapshot["Encrypted"] = False
        with self.assertRaises(ValueError):
            self.review()
