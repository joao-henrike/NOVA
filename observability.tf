# Optional observability resources. Separate reviewed plan; no automatic CD activation.
locals {
  alb_log_prefix = "alb"
  alb_log_bucket = "${local.name}-alb-logs-${data.aws_caller_identity.current.account_id}-${var.aws_region}"

  telemetry_log_names = merge(
    var.observability_vpc_flow_logs ? { flow = "/nova/${local.name}/vpc-flow" } : {},
    var.observability_rds_logs ? {
      app-postgresql = "/aws/rds/instance/${local.name}-db/postgresql"
      app-upgrade    = "/aws/rds/instance/${local.name}-db/upgrade"
      mon-postgresql = "/aws/rds/instance/${local.name}-monitoring-db/postgresql"
      mon-upgrade    = "/aws/rds/instance/${local.name}-monitoring-db/upgrade"
    } : {}
  )

  telemetry_log_arns = [for name in values(local.telemetry_log_names) : "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:${name}"]
}

# ALB traditional S3 delivery only supports SSE-S3, not SSE-KMS.
resource "aws_s3_bucket" "alb_access_logs" {
  count         = var.observability_alb_logs ? 1 : 0
  bucket        = local.alb_log_bucket
  force_destroy = false
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = var.observability_cost_approved && var.environment == "dev"
      error_message = "Approve logging cost and use the reviewed dev root."
    }
  }
}

resource "aws_s3_bucket_public_access_block" "alb_access_logs" {
  count                   = var.observability_alb_logs ? 1 : 0
  bucket                  = aws_s3_bucket.alb_access_logs[0].id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "alb_access_logs" {
  count  = var.observability_alb_logs ? 1 : 0
  bucket = aws_s3_bucket.alb_access_logs[0].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "alb_access_logs" {
  count  = var.observability_alb_logs ? 1 : 0
  bucket = aws_s3_bucket.alb_access_logs[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "alb_access_logs" {
  count  = var.observability_alb_logs ? 1 : 0
  bucket = aws_s3_bucket.alb_access_logs[0].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "alb_access_logs" {
  count  = var.observability_alb_logs ? 1 : 0
  bucket = aws_s3_bucket.alb_access_logs[0].id
  rule {
    id     = "reviewed-retention"
    status = "Enabled"
    filter {
      prefix = "${local.alb_log_prefix}/AWSLogs/${data.aws_caller_identity.current.account_id}/"
    }
    expiration {
      days = var.observability_alb_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = var.observability_alb_retention_days
    }
  }
  depends_on = [aws_s3_bucket_versioning.alb_access_logs]
}

resource "aws_s3_bucket_policy" "alb_access_logs" {
  count  = var.observability_alb_logs ? 1 : 0
  bucket = aws_s3_bucket.alb_access_logs[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowScopedALBDelivery"
        Effect    = "Allow"
        Principal = { Service = "logdelivery.elasticloadbalancing.amazonaws.com" }
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.alb_access_logs[0].arn}/${local.alb_log_prefix}/AWSLogs/${data.aws_caller_identity.current.account_id}/*"
        Condition = {
          ArnLike = { "aws:SourceArn" = "arn:aws:elasticloadbalancing:${var.aws_region}:${data.aws_caller_identity.current.account_id}:loadbalancer/app/${local.name}-alb/*" }
        }
      },
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.alb_access_logs[0].arn, "${aws_s3_bucket.alb_access_logs[0].arn}/*"]
        Condition = {
          Bool = { "aws:SecureTransport" = "false", "aws:PrincipalIsAWSService" = "false" }
        }
      }
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.alb_access_logs, aws_s3_bucket_ownership_controls.alb_access_logs, aws_s3_bucket_server_side_encryption_configuration.alb_access_logs]
}

# Dedicated KMS key for new CloudWatch log groups, not for traditional ALB S3 logs.
resource "aws_kms_key" "observability" {
  count                   = length(local.telemetry_log_names) > 0 ? 1 : 0
  description             = "NOVA opt-in VPC and RDS log encryption"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableAccountIAM"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "AllowExactCloudWatchLogGroups"
        Effect    = "Allow"
        Principal = { Service = "logs.${var.aws_region}.amazonaws.com" }
        Action    = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey"]
        Resource  = "*"
        Condition = {
          ArnEquals = { "kms:EncryptionContext:aws:logs:arn" = local.telemetry_log_arns }
        }
      }
    ]
  })
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = var.observability_cost_approved && var.environment == "dev"
      error_message = "Approve telemetry cost and use the reviewed dev root."
    }
  }
}

resource "aws_cloudwatch_log_group" "observability" {
  for_each          = local.telemetry_log_names
  name              = each.value
  retention_in_days = var.observability_cloudwatch_retention_days
  kms_key_id        = aws_kms_key.observability[0].arn
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_iam_role" "vpc_flow_logs" {
  count = var.observability_vpc_flow_logs ? 1 : 0
  name  = "${local.name}-vpc-flow-logs"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "vpc-flow-logs.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ec2:${var.aws_region}:${data.aws_caller_identity.current.account_id}:vpc-flow-log/*" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "vpc_flow_logs" {
  count = var.observability_vpc_flow_logs ? 1 : 0
  name  = "${local.name}-vpc-flow-logs-delivery"
  role  = aws_iam_role.vpc_flow_logs[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
        Resource = ["${aws_cloudwatch_log_group.observability["flow"].arn}:*", aws_cloudwatch_log_group.observability["flow"].arn]
      },
      {
        Effect   = "Allow"
        Action   = ["logs:DescribeLogGroups"]
        Resource = "*"
        Condition = {
          StringEquals = { "aws:RequestedRegion" = var.aws_region }
        }
      }
    ]
  })
}

resource "aws_flow_log" "observability" {
  count                    = var.observability_vpc_flow_logs ? 1 : 0
  vpc_id                   = aws_vpc.this.id
  traffic_type             = "ALL"
  log_destination_type     = "cloud-watch-logs"
  log_destination          = aws_cloudwatch_log_group.observability["flow"].arn
  iam_role_arn             = aws_iam_role.vpc_flow_logs[0].arn
  max_aggregation_interval = 600
  depends_on               = [aws_iam_role_policy.vpc_flow_logs]
}

# Basic RDS alarms for both databases; no expensive enhanced monitoring enabled.
locals {
  rds_observability_alarms = var.observability_rds_logs ? {
    app-storage     = { db = "${local.name}-db", metric = "FreeStorageSpace", statistic = "Minimum", threshold = 2147483648, comparison = "LessThanThreshold" }
    mon-storage     = { db = "${local.name}-monitoring-db", metric = "FreeStorageSpace", statistic = "Minimum", threshold = 2147483648, comparison = "LessThanThreshold" }
    app-cpu         = { db = "${local.name}-db", metric = "CPUUtilization", statistic = "Average", threshold = 85, comparison = "GreaterThanOrEqualToThreshold" }
    mon-cpu         = { db = "${local.name}-monitoring-db", metric = "CPUUtilization", statistic = "Average", threshold = 85, comparison = "GreaterThanOrEqualToThreshold" }
    app-connections = { db = "${local.name}-db", metric = "DatabaseConnections", statistic = "Maximum", threshold = var.observability_rds_connection_threshold, comparison = "GreaterThanOrEqualToThreshold" }
    mon-connections = { db = "${local.name}-monitoring-db", metric = "DatabaseConnections", statistic = "Maximum", threshold = var.observability_rds_connection_threshold, comparison = "GreaterThanOrEqualToThreshold" }
  } : {}
}

resource "aws_cloudwatch_metric_alarm" "rds_observability" {
  for_each            = local.rds_observability_alarms
  alarm_name          = "${local.name}-rds-${each.key}"
  alarm_description   = "NOVA RDS capacity signal; thresholds require workload calibration."
  namespace           = "AWS/RDS"
  metric_name         = each.value.metric
  statistic           = each.value.statistic
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = each.value.threshold
  comparison_operator = each.value.comparison
  treat_missing_data  = "missing"
  dimensions = {
    DBInstanceIdentifier = each.value.db
  }
  # Delivery remains separately approved; do not implicitly route alerts.
}
