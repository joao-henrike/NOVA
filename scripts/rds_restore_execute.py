#!/usr/bin/env python3
"""Explicitly approved sandbox RDS restore. Preview is read-only; never deletes."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from decimal import Decimal, InvalidOperation

from nova_config import load_config
from rds_restore_review import aws, validate


def one(response, key):
    rows = response[key]
    if len(rows) != 1:
        raise ValueError("Expected exactly one resource")
    return rows[0]


def isolated_routes(tables,vpc,subnets):
    if not tables or len({t["RouteTableId"] for t in tables})!=len(tables):
        raise ValueError("Missing or duplicate route tables")
    mains=[]
    explicit={}
    for table in tables:
        if table["VpcId"]!=vpc:
            raise ValueError("Route table scope mismatch")
        if not table["Routes"] or any(r.get("GatewayId")!="local" or r.get("State")!="active"
                  or not (r.get("DestinationCidrBlock") or r.get("DestinationIpv6CidrBlock")) for r in table["Routes"]):
            raise ValueError("Restore VPC must have local-only routes")
        for assoc in table["Associations"]:
            if assoc.get("Main"):
                mains.append(table["RouteTableId"])
            if assoc.get("SubnetId"):
                key=assoc["SubnetId"]
                if key in explicit:
                    raise ValueError("Ambiguous subnet association")
                explicit[key]=table["RouteTableId"]
    if len(mains)!=1:
        raise ValueError("Exact main route table required")
    return {s:explicit.get(s,mains[0]) for s in sorted(subnets)}


def plan(a, call=aws, config=load_config):
    c = config()
    region, account = c["AWS_REGION"], c["EXPECTED_AWS_ACCOUNT_ID"]
    if (not re.fullmatch(r"[0-9]{12}",a.protected_account) or a.protected_account==account
            or a.account != account or call(region, "sts", "get-caller-identity")["Account"] != account):
        raise ValueError("Account mismatch")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,254}", a.snapshot):
        raise ValueError("Use an exact snapshot identifier, not an ARN")
    cap = Decimal(a.approved_usd)
    if not cap.is_finite() or cap <= 0:
        raise ValueError("Explicit positive budget authorization required")
    snapshot = one(call(region, "rds", "describe-db-snapshots", "--db-snapshot-identifier", a.snapshot), "DBSnapshots")
    snapshot_tags = {x["Key"]: x["Value"] for x in call(region, "rds", "list-tags-for-resource",
                     "--resource-name", snapshot["DBSnapshotArn"])["TagList"]}
    # Never automatically restore a real production/customer-data backup.
    if snapshot_tags.get("Project") != "NOVA" or snapshot_tags.get("DataClassification") != "synthetic-test-only":
        raise ValueError("Explicit reviewed synthetic-data snapshot classification required")
    subnet = one(call(region, "rds", "describe-db-subnet-groups", "--db-subnet-group-name", a.subnet_group), "DBSubnetGroups")
    group = one(call(region, "ec2", "describe-security-groups", "--group-ids", a.security_group), "SecurityGroups")
    vpc = one(call(region, "ec2", "describe-vpcs", "--vpc-ids", group["VpcId"]), "Vpcs")
    instances = call(region, "rds", "describe-db-instances")["DBInstances"]
    if any(x["DBInstanceIdentifier"] == a.target for x in instances):
        raise ValueError("Restore target already exists; inspect, do not retry")
    live = {x["DBSubnetGroup"]["VpcId"] for x in instances if x["DBInstanceIdentifier"] in
            {"cloudstart-dev-db", "cloudstart-dev-monitoring-db"}}
    review = validate(snapshot, subnet, group, vpc, account, region, a.target, live)
    if not snapshot.get("VpcId") or not snapshot.get("SnapshotCreateTime") or not snapshot.get("DbiResourceId"):
        raise ValueError("Snapshot source identity incomplete")
    if group.get("GroupName") == "default" or group.get("OwnerId") != account or vpc.get("OwnerId") != account or vpc.get("IsDefault"):
        raise ValueError("Require nondefault account-owned sandbox network")
    if not snapshot["EngineVersion"].startswith("16."):
        raise ValueError("Only PostgreSQL 16 snapshots supported")
    if not 20 <= snapshot["AllocatedStorage"] <= 100:
        raise ValueError("Snapshot storage outside reviewed range")
    tags = {x["Key"]: x["Value"] for x in call(region, "rds", "list-tags-for-resource", "--resource-name",
            subnet["DBSubnetGroupArn"])["TagList"]}
    if subnet["DBSubnetGroupArn"]!=f"arn:aws:rds:{region}:{account}:subgrp:{a.subnet_group}":
        raise ValueError("Subnet group ARN mismatch")
    if tags.get("Project") != "NOVA" or tags.get("Environment") != "restore-sandbox":
        raise ValueError("Subnet group must be explicitly tagged for restore sandbox")
    ids = sorted({s["SubnetIdentifier"] for s in subnet["Subnets"]})
    if len(ids) < 2:
        raise ValueError("Restore subnet group requires at least two subnets")
    nets = call(region, "ec2", "describe-subnets", "--subnet-ids", *ids)["Subnets"]
    if {s["SubnetId"] for s in nets} != set(ids) or len({s["AvailabilityZone"] for s in nets}) < 2 or any(
            s["VpcId"] != vpc["VpcId"] or s["OwnerId"] != account or s.get("MapPublicIpOnLaunch") or
            s.get("State") != "available" for s in nets):
        raise ValueError("Subnet scope or AZ coverage mismatch")
    tables=call(region,"ec2","describe-route-tables","--filters","Name=vpc-id,Values="+vpc["VpcId"])["RouteTables"]
    route_mapping=isolated_routes(tables,vpc["VpcId"],ids)
    request = ["rds", "restore-db-instance-from-db-snapshot", "--db-instance-identifier", a.target,
               "--db-snapshot-identifier", review["snapshot_arn"], "--db-instance-class", "db.t4g.micro",
               "--db-subnet-group-name", review["subnet_group"], "--vpc-security-group-ids", review["security_group"],
               "--no-publicly-accessible", "--no-multi-az", "--deletion-protection",
               "--tags", "Key=Project,Value=NOVA", "Key=Environment,Value=restore-sandbox"]
    return {"account": account, "protected_account":a.protected_account, "region": region, "target": a.target, "snapshot": review["snapshot_arn"],
            "route_tables":route_mapping,"security_group":group["GroupId"],"subnet_group":subnet["DBSubnetGroupName"],
            "data_classification": "synthetic-test-only",
            "snapshot_created": snapshot["SnapshotCreateTime"], "source_resource_id": snapshot["DbiResourceId"],
            "engine_version": snapshot["EngineVersion"], "storage_gib": snapshot["AllocatedStorage"],
            "vpc": review["vpc"], "subnets": ids, "request": request, "approved_budget_usd": str(cap),
            "budget_is_not_hard_limit": True, "data_validation": "PENDING"}


def fingerprint(p):
    return hashlib.sha256(json.dumps(p, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def execute(a, call=aws, config=load_config):
    p = plan(a, call, config)
    h = fingerprint(p)
    if a.approve is None:
        return {"status": "PREVIEW_ONLY", "approval_sha256": h, "plan": p}
    if a.approve != h:
        raise ValueError("Plan changed or approval hash mismatch")
    if a.confirm != "RESTORE " + p["account"] + " " + p["target"]:
        raise ValueError("Exact account/target confirmation required")
    # Re-read all guards immediately before the sole mutating API.
    if fingerprint(plan(a, call, config)) != h:
        raise ValueError("Scope changed before execution")
    response = call(p["region"], *p["request"])["DBInstance"]
    if response["DBInstanceIdentifier"] != p["target"]:
        raise ValueError("Unexpected restore response; inspect AWS before retry")
    return {"status": "RESTORE_REQUEST_ACCEPTED", "target": p["target"],
            "db_status": response["DBInstanceStatus"], "resource_id":response.get("DbiResourceId"),
            "account":p["account"],"region":p["region"],"data_validation": "PENDING",
            "cleanup": "MANUAL_REVIEW_REQUIRED", "approval_sha256": h}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("account", "protected-account", "snapshot", "subnet-group", "security-group", "target", "approved-usd"):
        p.add_argument("--"+arg, required=True)
    p.add_argument("--approve")
    p.add_argument("--confirm")
    a = p.parse_args()
    try:
        print(json.dumps(execute(a), indent=2))
        return 0
    except (ValueError, InvalidOperation, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print("Restore blocked or outcome uncertain: " + type(exc).__name__ +
              ". Inspect exact target in AWS before retrying.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
