#!/usr/bin/env bash
set -euo pipefail
export AWS_PAGER=""
account="${1:?Usage: bash finops/live-url.sh EXPECTED_ACCOUNT_ID}"
[[ "$account" =~ ^[0-9]{12}$ ]] || exit 2
region=us-east-1
[[ "$(aws sts get-caller-identity --query Account --output text --region "$region")" == "$account" ]] || { echo "Wrong AWS account." >&2; exit 1; }
revision="$(aws ecs describe-services --cluster cloudstart-dev-cluster --services cloudstart-dev-monitoring --region "$region" --query 'services[0].taskDefinition' --output text)"
config="$(aws ecs describe-task-definition --task-definition "$revision" --region "$region" --query "taskDefinition.containerDefinitions[?name=='finops-collector'].environment[] | [?name=='NOVA_FINOPS_REPORT_BUCKET' || name=='NOVA_FINOPS_REPORT_KMS_ARN']" --output json)"
bucket="$(jq -er '.[] | select(.name=="NOVA_FINOPS_REPORT_BUCKET") | .value' <<< "$config")"
kms="$(jq -er '.[] | select(.name=="NOVA_FINOPS_REPORT_KMS_ARN") | .value' <<< "$config")"
[[ "$bucket" == cloudstart-dev-mon-* && "$kms" == "arn:aws:kms:us-east-1:$account:key/"* ]] || { echo "Wrong report scope." >&2; exit 1; }
aws s3api head-object --bucket "$bucket" --key finops/live-report.html --expected-bucket-owner "$account" --region "$region" --output json |
  jq -e --arg kms "$kms" '.ServerSideEncryption == "aws:kms" and .SSEKMSKeyId == $kms and (.ContentType | startswith("text/html")) and .ContentLength > 0 and .ContentLength <= 4000000' >/dev/null
echo "Private bearer URL, expires in up to 15 minutes. Do not share or record it." >&2
aws s3 presign "s3://$bucket/finops/live-report.html" --expires-in 900 --region "$region"
