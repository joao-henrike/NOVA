# Separate, opt-in read-only role for pre-rebuild review.
# A future mutation role requires separate reviewed policy and sandbox acceptance.
locals {
  rebuild_review_subject = "repo:joao-henrike@${var.github_owner_id}/NOVA@${var.github_repository_id}:environment:development-rebuild"
  rebuild_review_objects = concat(
    [local.state_object_arn, local.state_lock_object_arn],
    local.legacy_state_read_arns,
    [for arn in local.legacy_state_read_arns : "${arn}.tflock"],
  )
  rebuild_review_metadata_actions = [
    "ecs:DescribeClusters",
    "elasticloadbalancing:DescribeLoadBalancers",
    "elasticloadbalancing:DescribeTargetGroups",
    "iam:GetRole",
    "ecr:DescribeRepositories",
    "rds:DescribeDBInstances",
    "rds:DescribeDBSubnetGroups",
    "secretsmanager:DescribeSecret",
    "sts:GetCallerIdentity",
  ]
  rebuild_review_bucket_actions = ["s3:GetBucketLocation", "s3:GetBucketVersioning", "s3:ListBucket"]
  rebuild_review_object_actions = ["s3:GetObject", "s3:GetObjectVersion"]
}

data "aws_iam_policy_document" "rebuild_review_trust" {
  statement {
    sid     = "TrustOnlyNOVARebuildEnvironment"
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [local.rebuild_review_subject]
    }
  }
}

resource "aws_iam_role" "github_actions_rebuild_review" {
  count                = var.enable_rebuild_review_role ? 1 : 0
  name                 = "cloudstart-nova-github-actions-rebuild"
  assume_role_policy   = data.aws_iam_policy_document.rebuild_review_trust.json
  max_session_duration = 3600

  tags = {
    Name       = "cloudstart-nova-github-actions-rebuild"
    Purpose    = "NOVA pre-rebuild read-only state review"
    Repository = var.github_repository
  }

  lifecycle {
    precondition {
      condition     = data.aws_caller_identity.current.account_id == var.expected_account_id && var.state_bucket_name == "cloudstart-nova-terraform-state-${var.expected_account_id}"
      error_message = "Rebuild review requires the selected account and its dedicated NOVA state bucket."
    }

    precondition {
      condition     = local.github_oidc_provider_has_sts_audience
      error_message = "The OIDC provider must already trust the STS audience."
    }
  }
}

data "aws_iam_policy_document" "rebuild_review_permissions" {
  statement {
    sid       = "ReadOnlyInventoryMetadata"
    effect    = "Allow"
    actions   = local.rebuild_review_metadata_actions
    resources = ["*"]
  }

  statement {
    sid       = "ReadDedicatedStateBucketMetadata"
    effect    = "Allow"
    actions   = local.rebuild_review_bucket_actions
    resources = [local.state_bucket_arn]
  }

  statement {
    sid       = "ReadOnlyApprovedStatesAndLocks"
    effect    = "Allow"
    actions   = local.rebuild_review_object_actions
    resources = local.rebuild_review_objects
  }

  # Fail closed even if another identity policy is attached to this review role.
  statement {
    sid    = "DenyEverythingExceptReviewReads"
    effect = "Deny"
    not_actions = concat(
      local.rebuild_review_metadata_actions,
      local.rebuild_review_bucket_actions,
      local.rebuild_review_object_actions,
    )
    resources = ["*"]
  }

  statement {
    sid           = "DenyOtherBucketReads"
    effect        = "Deny"
    actions       = local.rebuild_review_bucket_actions
    not_resources = [local.state_bucket_arn]
  }

  statement {
    sid           = "DenyOtherObjectReads"
    effect        = "Deny"
    actions       = local.rebuild_review_object_actions
    not_resources = local.rebuild_review_objects
  }
}

resource "aws_iam_role_policy" "github_actions_rebuild_review" {
  count  = var.enable_rebuild_review_role ? 1 : 0
  name   = "nova-rebuild-review-only"
  role   = aws_iam_role.github_actions_rebuild_review[0].name
  policy = data.aws_iam_policy_document.rebuild_review_permissions.json
}
