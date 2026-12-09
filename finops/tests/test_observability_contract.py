import pathlib
import re
import unittest

ROOT=pathlib.Path(__file__).resolve().parents[2]

class ObservabilityContracts(unittest.TestCase):
    def test_default_off(self):
        variables=(ROOT/"variables.tf").read_text()
        for name in ("observability_cost_approved","observability_alb_logs","observability_vpc_flow_logs","observability_rds_logs"):
            self.assertRegex(variables,r'variable "'+name+r'"\s*\{[^}]*default\s*=\s*false')

    def test_alb_delivery_and_protection(self):
        source=(ROOT/"observability.tf").read_text()
        for marker in ('sse_algorithm = "AES256"','object_ownership = "BucketOwnerEnforced"','block_public_access','logdelivery.elasticloadbalancing.amazonaws.com','aws:SourceArn','prevent_destroy = true'):
            if marker=="block_public_access":
                marker="block_public_acls"
            self.assertIn(marker,source)
        self.assertIn('depends_on = [aws_s3_bucket_policy.alb_access_logs]',(ROOT/"ecs.tf").read_text())

    def test_rds_exports_and_kms_scope(self):
        source=(ROOT/"observability.tf").read_text()
        self.assertIn('"kms:EncryptionContext:aws:logs:arn" = local.telemetry_log_arns',source)
        self.assertIn('"aws:SourceAccount" = data.aws_caller_identity.current.account_id',source)
        for path in ("rds.tf","monitoring.tf"):
            self.assertIn('enabled_cloudwatch_logs_exports = var.observability_rds_logs ? ["postgresql", "upgrade"] : []',(ROOT/path).read_text())

    def test_cloudwatch_minimum_retention(self):
        variables=(ROOT/"variables.tf").read_text()
        section=variables.split('variable "observability_cloudwatch_retention_days" {',1)[1].split('variable "',1)[0]
        self.assertRegex(section,r"default\s*=\s*365")
        self.assertIn("contains([365, 400, 545, 731]",section)
