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

    def test_tls_policy_requires_all_objects_and_no_extra_condition(self):
        bucket="example"
        arn="arn:aws:s3:::example"
        statement={"Effect":"Deny","Principal":"*","Action":"s3:*","Resource":[arn,arn+"/*"],
                   "Condition":{"Bool":{"aws:SecureTransport":"false"}}}
        self.assertTrue(s.tls_policy({"Statement":[statement]},bucket))
        statement["Resource"]=[arn]
        self.assertFalse(s.tls_policy({"Statement":[statement]},bucket))
        statement["Resource"]=[arn,arn+"/*"]
        statement["Condition"]["StringEquals"]={"aws:PrincipalAccount":"111111111111"}
        self.assertFalse(s.tls_policy({"Statement":[statement]},bucket))

    def test_state_metadata(self):
        def fake(region, service, op, *args):
            responses={
                "get-caller-identity":{"Account":"222222222222"},
                "get-bucket-versioning":{"Status":"Enabled"},
                "get-bucket-location":{"LocationConstraint":None},
                "get-bucket-policy":{"Policy":__import__("json").dumps({"Statement":[{"Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::cloudstart-nova-terraform-state-222222222222","arn:aws:s3:::cloudstart-nova-terraform-state-222222222222/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]})},
                "get-public-access-block":{"PublicAccessBlockConfiguration":dict.fromkeys(("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets"),True)},
                "get-bucket-encryption":{"ServerSideEncryptionConfiguration":{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}},
                "get-bucket-ownership-controls":{"OwnershipControls":{"Rules":[{"ObjectOwnership":"BucketOwnerEnforced"}]}},
                "get-bucket-lifecycle-configuration":{"Rules":[{"ID":"expire-noncurrent-state-versions","Status":"Enabled","Filter":{"Prefix":""},"NoncurrentVersionExpiration":{"NoncurrentDays":30}}]}
            }
            return responses[op]
        self.assertEqual(s.review(fake,"222222222222","us-east-1","cloudstart-nova-terraform-state-222222222222")["status"],"PASS")
        with self.assertRaises(ValueError):
            s.review(fake,"222222222222","us-east-1","wrong")
