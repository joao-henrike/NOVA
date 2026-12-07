#!/usr/bin/env python3
"""Two separately approved operations for a synthetic sandbox restore only.

Preview reads metadata. No bulk deletion, no automatic retry or network change.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from nova_config import load_config
from release_plan_gate import private_file
from rds_restore_review import aws
from rds_restore_execute import one, isolated_routes, fingerprint
from rds_restore_status import inspect

def receipt(raw,expected,a):
    if not re.fullmatch(r"[0-9a-f]{64}",expected) or hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError("SQL evidence hash mismatch")
    info=json.loads(raw)
    if (info["account"]!=a.account or info["target"]!=a.target or info["resource_id"]!=a.resource_id
            or info["status"]!="SYNTHETIC_FIXTURE_VERIFIED" or info["fixture_schema_verified"] is not True
            or info["fixture_data_verified"] is not True or type(info["rows"]) is not int
            or not 1<=info["rows"]<=10000 or not re.fullmatch(r"[0-9a-f]{64}",info["sha256"])):
        raise ValueError("SQL fixture evidence mismatch")
    return {"rows":info["rows"],"fixture_sha256":info["sha256"],"receipt_sha256":expected}

def preview(a,call=aws,config=load_config):
    c=config()
    account,region=c["EXPECTED_AWS_ACCOUNT_ID"],c["AWS_REGION"]
    if (not re.fullmatch(r"[0-9]{12}",a.protected_account) or account==a.protected_account or a.account!=account
            or not re.fullmatch(r"nova-restore-[a-z0-9](?:[a-z0-9-]{0,40}[a-z0-9])?",a.target)
            or "--" in a.target or not re.fullmatch(r"db-[A-Za-z0-9]+",a.resource_id)
            or a.stage not in ("unlock","delete") or call(region,"sts","get-caller-identity")["Account"]!=account):
        raise ValueError("Invalid cleanup scope")
    evidence=receipt(private_file(a.receipt),a.receipt_sha256,a)
    db=one(call(region,"rds","describe-db-instances","--db-instance-identifier",a.target),"DBInstances")
    info=inspect(db,account,region,a.target,a.resource_id,a.vpc,a.security_group,a.subnet_group,protected=a.stage=="unlock")
    if info["status"]!="AVAILABLE_METADATA_ONLY" or db.get("PendingModifiedValues") or db.get("ReadReplicaDBInstanceIdentifiers"):
        raise ValueError("Restore must be available without pending modifications or replicas")
    tags={x["Key"]:x["Value"] for x in call(region,"rds","list-tags-for-resource","--resource-name",db["DBInstanceArn"])["TagList"]}
    if tags.get("Project")!="NOVA" or tags.get("Environment")!="restore-sandbox":
        raise ValueError("Restore tags mismatch")
    tables=call(region,"ec2","describe-route-tables","--filters","Name=vpc-id,Values="+a.vpc)["RouteTables"]
    routes=isolated_routes(tables,a.vpc,[x["SubnetIdentifier"] for x in db["DBSubnetGroup"]["Subnets"]])
    group=one(call(region,"ec2","describe-security-groups","--group-ids",a.security_group),"SecurityGroups")
    if group["GroupId"]!=a.security_group or group["OwnerId"]!=account or group["VpcId"]!=a.vpc or group.get("IpPermissions"):
        raise ValueError("Close probe ingress in separate reviewed operation first")
    source=one(call(region,"rds","describe-db-snapshots","--db-snapshot-identifier",a.source_snapshot),"DBSnapshots")
    if (source["DBSnapshotArn"]!=f"arn:aws:rds:{region}:{account}:snapshot:{a.source_snapshot}"
            or source["Status"]!="available" or source["SnapshotType"]!="manual" or source["Encrypted"] is not True
            or source["DbiResourceId"]!=a.source_resource_id or source["DbiResourceId"]==a.resource_id
            or source["DBInstanceIdentifier"] not in ("cloudstart-dev-db","cloudstart-dev-monitoring-db")):
        raise ValueError("Original synthetic snapshot must be retained")
    st={x["Key"]:x["Value"] for x in call(region,"rds","list-tags-for-resource","--resource-name",source["DBSnapshotArn"])["TagList"]}
    if st.get("Project")!="NOVA" or st.get("DataClassification")!="synthetic-test-only":
        raise ValueError("Source classification missing")
    final=a.target+"-final"
    if a.stage=="unlock":
        request=["rds","modify-db-instance","--db-instance-identifier",a.target,"--no-deletion-protection","--apply-immediately"]
    else:
        # Listing by target is insufficient: the final identifier is account-wide.
        snapshots=call(region,"rds","describe-db-snapshots","--snapshot-type","manual")["DBSnapshots"]
        if any(s["DBSnapshotIdentifier"]==final for s in snapshots):
            raise ValueError("Final snapshot identifier already exists")
        request=["rds","delete-db-instance","--db-instance-identifier",a.target,
                 "--no-skip-final-snapshot","--final-db-snapshot-identifier",final,"--no-delete-automated-backups"]
    return {"account":account,"protected_account":a.protected_account,"region":region,
            "stage":a.stage,"target":a.target,"resource_id":a.resource_id,"vpc":a.vpc,
            "route_tables":routes,"source_snapshot":source["DBSnapshotArn"],"source_resource_id":a.source_resource_id,
            "evidence":evidence,"final_snapshot":final,"request":request,
            "receipt_provenance_verified":False,"full_data_restore_accepted":False}

def execute(a,call=aws,config=load_config):
    p=preview(a,call,config)
    h=fingerprint(p)
    if not a.approve:
        return {"status":"PREVIEW_ONLY","approval_sha256":h,"plan":p}
    if a.approve!=h or a.confirm!=f"CLEANUP {a.stage.upper()} {a.account} {a.target}":
        raise ValueError("Exact phase approval required")
    if fingerprint(preview(a,call,config))!=h:
        raise ValueError("Scope changed")
    response=call(p["region"],*p["request"])["DBInstance"]
    if response["DBInstanceIdentifier"]!=a.target or response["DbiResourceId"]!=a.resource_id:
        raise ValueError("Unexpected AWS response; inspect before retry")
    return {"status":"REQUEST_ACCEPTED","stage":a.stage,"target":a.target,
            "resource_id":a.resource_id,"db_status":response["DBInstanceStatus"],
            "final_snapshot":p["final_snapshot"],"cleanup_complete":False,"approval_sha256":h}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stage",choices=["unlock","delete"],required=True)
    for k in ("account","protected-account","target","resource-id","vpc","security-group","subnet-group",
              "source-snapshot","source-resource-id","receipt-sha256"):
        p.add_argument("--"+k,required=True)
    p.add_argument("--receipt",type=Path,required=True)
    p.add_argument("--approve")
    p.add_argument("--confirm")
    a=p.parse_args()
    try:
        print(json.dumps(execute(a),indent=2))
        return 2
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print("Cleanup blocked or outcome uncertain: "+type(exc).__name__+". Inspect AWS before retrying.",file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
