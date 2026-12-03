import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class RebuildReviewTests(unittest.TestCase):
    def test_role_is_opt_in_and_trust_is_separate(self):
        variables = (ROOT / "bootstrap/github-oidc/variables.tf").read_text()
        policy = (ROOT / "bootstrap/github-oidc/rebuild-review.tf").read_text()
        self.assertRegex(variables, r'variable "enable_rebuild_review_role"\s*\{[^}]*default\s*=\s*false')
        self.assertIn("environment:development-rebuild", policy)
        self.assertIn('values   = ["sts.amazonaws.com"]', policy)
        self.assertIn('name                 = "cloudstart-nova-github-actions-rebuild"', policy)

    def test_review_actions_are_reads(self):
        policy = (ROOT / "bootstrap/github-oidc/rebuild-review.tf").read_text()
        local = policy.split('data "aws_iam_policy_document"', 1)[0]
        actions = re.findall(r'"([a-z0-9-]+:[A-Za-z]+)"', local)
        self.assertTrue(actions)
        self.assertTrue(all(a.split(":")[1].startswith(("Get", "Describe", "List")) for a in actions))
        self.assertIn("DenyEverythingExceptReviewReads", policy)
        self.assertIn("DenyOtherObjectReads", policy)
        self.assertIn("DenyOtherBucketReads", policy)
        self.assertIn("s3:GetObjectVersion", policy)

    def test_restrictable_metadata_not_in_discovery(self):
        policy = (ROOT / "bootstrap/github-oidc/rebuild-review.tf").read_text()
        discovery = policy.split("rebuild_review_discovery_actions = [", 1)[1].split("]", 1)[0]
        for action in ("iam:GetRole", "secretsmanager:DescribeSecret", "ecr:DescribeRepositories",
                       "ecs:DescribeClusters", "rds:DescribeDBInstances", "rds:DescribeDBSubnetGroups"):
            self.assertNotIn(action, discovery)
            self.assertIn(action, policy)
        self.assertIn("not_resources = distinct(statement.value.resources)", policy)
        self.assertIn("local.rebuild_review_scoped_reads", policy)

    def test_state_encryption_migration_is_blocked(self):
        policy = (ROOT / "bootstrap/main.tf").read_text()
        self.assertIn('sse_algorithm = "AES256"', policy)
        self.assertIn('condition     = var.state_kms_key_arn == ""', policy)
        self.assertIn("prevent_destroy = true", policy)

    def test_workflow_is_review_only(self):
        workflow = (ROOT / ".github/workflows/rebuild-dev.yml").read_text()
        for marker in ("workflow_dispatch:", "REBUILD REVIEW", "development-rebuild",
                       "NOVA_REBUILD_REVIEW_READY", "AWS_REBUILD_ROLE_ARN",
                       "nova_state_recovery.py", "role-duration-seconds: 900"):
            self.assertIn(marker, workflow)
        for marker in ("  push:", "AWS_CD_ROLE_ARN", "terraform apply", "terraform destroy",
                       "state rm", "upload-artifact", "provision-db-credentials"):
            self.assertNotIn(marker, workflow)
