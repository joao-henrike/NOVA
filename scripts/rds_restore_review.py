#!/usr/bin/env python3
"""Read-only RDS restoration review for a dedicated, isolated sandbox."""
import argparse
import json
import re
import subprocess
import sys
from nova_config import load_config


def aws(region, *args):
    p = subprocess.run(["aws", *args, "--region", region, "--output", "json", "--no-cli-pager"],
                       check=True, capture_output=True, text=True, timeout=60)
    return json.loads(p.stdout)


def validate(snapshot, subnet, group, vpc, account, region, name, live_vpcs):
    if not re.fullmatch(r"nova-restore-[a-z0-9](?:[a-z0-9-]{0,40}[a-z0-9])?", name) or "--" in name:
        raise ValueError("Restore target must be a unique nova-restore identifier")
    arn = snapshot["DBSnapshotArn"]
    if not arn.startswith(f"arn:aws:rds:{region}:{account}:snapshot:"):
        raise ValueError("Snapshot account or region mismatch")
    if snapshot["Status"] != "available" or snapshot["SnapshotType"] != "manual" or not snapshot["Encrypted"]:
        raise ValueError("Expected available encrypted manual snapshot")
    if snapshot["DBInstanceIdentifier"] not in {"cloudstart-dev-db", "cloudstart-dev-monitoring-db"}:
        raise ValueError("Snapshot is not from the reviewed NOVA dev databases")
    if snapshot["Engine"] != "postgres":
        raise ValueError("Only PostgreSQL restoration is supported")
    if subnet["SubnetGroupStatus"] != "Complete" or subnet["VpcId"] != group["VpcId"] or vpc["VpcId"] != group["VpcId"]:
        raise ValueError("Sandbox networking is inconsistent")
    if vpc["VpcId"] in live_vpcs or vpc["VpcId"] == snapshot.get("VpcId"):
        raise ValueError("Sandbox VPC must be isolated from source and current dev")
    for resource in (vpc, group):
        tags = {t["Key"]: t["Value"] for t in resource.get("Tags", [])}
        if tags.get("Project") != "NOVA" or tags.get("Environment") != "restore-sandbox":
            raise ValueError("Sandbox VPC and security group require explicit ownership tags")
    if group.get("IpPermissions"):
        raise ValueError("Restore security group must initially have no ingress")
    return {"status": "REVIEW_ONLY", "target": name, "snapshot_arn": arn, "vpc": vpc["VpcId"],
            "subnet_group": subnet["DBSubnetGroupName"], "security_group": group["GroupId"],
            "engine": "postgres", "engine_version": snapshot["EngineVersion"],
            "publicly_accessible": False, "source_unchanged": True,
            "execution": "NOT_IMPLEMENTED", "data_validation": "PENDING"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--subnet-group", required=True)
    p.add_argument("--security-group", required=True)
    p.add_argument("--target", required=True)
    a = p.parse_args()
    try:
        c = load_config()
        account, region = c["EXPECTED_AWS_ACCOUNT_ID"], c["AWS_REGION"]
        if a.account != account or aws(region, "sts", "get-caller-identity")["Account"] != account:
            raise ValueError("Wrong AWS account")
        snapshot = aws(region, "rds", "describe-db-snapshots", "--db-snapshot-identifier", a.snapshot)["DBSnapshots"][0]
        subnet = aws(region, "rds", "describe-db-subnet-groups", "--db-subnet-group-name", a.subnet_group)["DBSubnetGroups"][0]
        group = aws(region, "ec2", "describe-security-groups", "--group-ids", a.security_group)["SecurityGroups"][0]
        vpc = aws(region, "ec2", "describe-vpcs", "--vpc-ids", group["VpcId"])["Vpcs"][0]
        instances = aws(region, "rds", "describe-db-instances")["DBInstances"]
        if any(x["DBInstanceIdentifier"] == a.target for x in instances):
            raise ValueError("Target already exists")
        live = {x["DBSubnetGroup"]["VpcId"] for x in instances if x["DBInstanceIdentifier"] in {"cloudstart-dev-db", "cloudstart-dev-monitoring-db"}}
        print(json.dumps(validate(snapshot, subnet, group, vpc, account, region, a.target, live), indent=2))
    except (ValueError, KeyError, IndexError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Restore review blocked: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
