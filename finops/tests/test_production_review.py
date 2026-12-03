import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import production_review as p
import state_protection_review as s


class ProductionReviewTests(unittest.TestCase):
    def manifest(self):
        return dict(commit="a"*40,development_account="111111111111",production_account="222222222222",
                    region="us-east-1",state_bucket="cloudstart-nova-terraform-state-222222222222",
                    state_key="cloudstart/prod/terraform.tfstate",frontend_digest="sha256:"+"a"*64,
                    backend_digest="sha256:"+"b"*64,approved_monthly_usd=100,rto_minutes=60,rpo_minutes=15)

    def test_release_never_approved(self):
        self.assertEqual(p.validate(self.manifest())["execution"],"DISABLED")

    def test_wrong_scope_rejected(self):
        for change in ({"production_account":"111111111111"},{"state_key":"cloudstart/dev/terraform.tfstate"},
                       {"frontend_digest":"latest"},{"approved_monthly_usd":float("nan")}):
            with self.assertRaises(ValueError):
                p.validate(dict(self.manifest(),**change))

    def test_state_metadata(self):
        def fake(region, service, op, *args):
            responses={
                "get-caller-identity":{"Account":"222222222222"},
                "get-bucket-versioning":{"Status":"Enabled"},
                "get-public-access-block":{"PublicAccessBlockConfiguration":dict.fromkeys(("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets"),True)},
                "get-bucket-encryption":{"ServerSideEncryptionConfiguration":{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}},
                "get-bucket-ownership-controls":{"OwnershipControls":{"Rules":[{"ObjectOwnership":"BucketOwnerEnforced"}]}},
                "get-bucket-lifecycle-configuration":{"Rules":[{"ID":"expire-noncurrent-state-versions","Status":"Enabled","NoncurrentVersionExpiration":{"NoncurrentDays":30}}]}
            }
            return responses[op]
        self.assertEqual(s.review(fake,"222222222222","us-east-1","cloudstart-nova-terraform-state-222222222222")["status"],"PASS")
        with self.assertRaises(ValueError):
            s.review(fake,"222222222222","us-east-1","wrong")
