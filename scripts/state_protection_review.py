#!/usr/bin/env python3
"""Read-only backend security review. Never downloads state or changes encryption."""
import argparse
import json
import subprocess
import sys
from nova_config import load_config


def aws(region, *args):
    p = subprocess.run(["aws", *args, "--region", region, "--output", "json", "--no-cli-pager"],
                       capture_output=True, text=True, check=True, timeout=60)
    return json.loads(p.stdout)


def tls_policy(policy, bucket):
    """Recognize the exact unconditional-on-other-context TLS deny contract.
    Other semantically equivalent policies require separate manual review.
    """
    arn = "arn:aws:s3:::" + bucket
    for s in policy.get("Statement", []):
        actions = s.get("Action", [])
        resources = s.get("Resource", [])
        if isinstance(actions, str):
            actions = [actions]
        if isinstance(resources, str):
            resources = [resources]
        if (s.get("Effect") == "Deny" and s.get("Principal") in ("*", {"AWS": "*" }, {"AWS": ["*"]})
                and "s3:*" in actions and {arn, arn+"/*"} <= set(resources)
                and s.get("Condition") == {"Bool": {"aws:SecureTransport": "false"}}
                and not ({"NotAction", "NotResource", "NotPrincipal"} & s.keys())):
            return True
    return False


def review(call, account, region, bucket):
    if bucket != f"cloudstart-nova-terraform-state-{account}" or region != "us-east-1":
        raise ValueError("Unexpected state scope")
    if call(region, "sts", "get-caller-identity")["Account"] != account:
        raise ValueError("Wrong AWS account")
    common = ("--bucket", bucket, "--expected-bucket-owner", account)
    version = call(region, "s3api", "get-bucket-versioning", *common)
    public = call(region, "s3api", "get-public-access-block", *common)["PublicAccessBlockConfiguration"]
    encryption = call(region, "s3api", "get-bucket-encryption", *common)["ServerSideEncryptionConfiguration"]["Rules"]
    ownership = call(region, "s3api", "get-bucket-ownership-controls", *common)["OwnershipControls"]["Rules"]
    rules = call(region, "s3api", "get-bucket-lifecycle-configuration", *common)["Rules"]
    location = call(region, "s3api", "get-bucket-location", *common).get("LocationConstraint")
    policy = json.loads(call(region, "s3api", "get-bucket-policy", *common)["Policy"])
    mode = encryption[0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"]
    retention = next((x.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays") for x in rules
                      if x["ID"] == "expire-noncurrent-state-versions" and x["Status"] == "Enabled"
                      and (x.get("Filter") in ({}, {"Prefix": ""}) or ("Filter" not in x and x.get("Prefix") == ""))), None)
    checks = {"region": (location or "us-east-1") == region,
              "deny_insecure_transport": tls_policy(policy, bucket),
              "versioning": version.get("Status") == "Enabled",
              "public_access_block": all(public.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")),
              "encryption": len(encryption) == 1 and mode in ("AES256","aws:kms"),
              "bucket_owner_enforced": any(x["ObjectOwnership"]=="BucketOwnerEnforced" for x in ownership),
              "noncurrent_retention": isinstance(retention,int) and retention>=30}
    return {"status":"PASS" if all(checks.values()) else "FAIL", "checks":checks,
            "encryption_mode":mode,"noncurrent_retention_days":retention,
            "kms_policy_review":"PENDING","cross_region_replication":"NOT_VERIFIED",
            "restore_test":"PENDING","state_values_read":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account",required=True)
    a=p.parse_args()
    try:
        c=load_config()
        if a.account!=c["EXPECTED_AWS_ACCOUNT_ID"]: raise ValueError("Account mismatch")
        result=review(aws,a.account,c["AWS_REGION"],c["TF_STATE_BUCKET"])
        print(json.dumps(result,indent=2))
        return 2 if result["status"]=="PASS" else 1
    except (ValueError,KeyError,IndexError,OSError,subprocess.SubprocessError) as exc:
        print(f"State protection review blocked: {type(exc).__name__}",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
