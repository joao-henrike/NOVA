#!/usr/bin/env python3
"""Read-only restore status and bounded wait for exact sandbox RDS identity."""
import argparse
import json
import re
import subprocess
import sys
import time
from nova_config import load_config
from rds_restore_review import aws
from rds_restore_execute import one, isolated_routes

PENDING={"creating","starting","backing-up","modifying","storage-optimization","configuring-enhanced-monitoring","configuring-iam-database-auth","configuring-log-exports"}

def inspect(db,account,region,target,resource_id,vpc,group,subnet,protected=True):
    if (db["DBInstanceIdentifier"]!=target or db["DBInstanceArn"]!=f"arn:aws:rds:{region}:{account}:db:{target}"
            or db["DbiResourceId"]!=resource_id or db["Engine"]!="postgres"
            or not db["EngineVersion"].startswith("16.") or db["PubliclyAccessible"] is not False
            or db["StorageEncrypted"] is not True or db["DeletionProtection"] is not protected
            or db["DBSubnetGroup"]["VpcId"]!=vpc or db["DBSubnetGroup"]["DBSubnetGroupName"]!=subnet
            or {g["VpcSecurityGroupId"] for g in db["VpcSecurityGroups"]}!={group}):
        raise ValueError("Restore identity or protection mismatch")
    state=db["DBInstanceStatus"]
    if state not in PENDING|{"available"}:
        raise ValueError("Unexpected restore state")
    endpoint=db.get("Endpoint",{})
    if state=="available" and (not endpoint.get("Address","").endswith(f".{region}.rds.amazonaws.com") or endpoint.get("Port")!=5432):
        raise ValueError("Unexpected database endpoint")
    return {"status":"AVAILABLE_METADATA_ONLY" if state=="available" else "PENDING",
            "db_status":state,"target":target,"resource_id":resource_id,
            "endpoint":endpoint.get("Address") if state=="available" else None,
            "data_validation":"PENDING","cleanup":"NOT_AUTHORIZED"}

def poll(a,call=aws,config=load_config,sleep=time.sleep,clock=time.monotonic):
    cfg=config()
    account,region=cfg["EXPECTED_AWS_ACCOUNT_ID"],cfg["AWS_REGION"]
    if (not re.fullmatch(r"[0-9]{12}",a.protected_account) or account==a.protected_account
            or a.account!=account or not re.fullmatch(r"nova-restore-[a-z0-9-]{1,42}",a.target)
            or not re.fullmatch(r"db-[A-Za-z0-9]+",a.resource_id) or not 0<=a.wait_seconds<=3600):
        raise ValueError("Invalid scope")
    start=clock()
    while True:
        if call(region,"sts","get-caller-identity")["Account"]!=account:
            raise ValueError("Account mismatch")
        db=one(call(region,"rds","describe-db-instances","--db-instance-identifier",a.target),"DBInstances")
        result=inspect(db,account,region,a.target,a.resource_id,a.vpc,a.security_group,a.subnet_group)
        tags={t["Key"]:t["Value"] for t in call(region,"rds","list-tags-for-resource","--resource-name",db["DBInstanceArn"])["TagList"]}
        if tags.get("Project")!="NOVA" or tags.get("Environment")!="restore-sandbox":
            raise ValueError("Restore tags mismatch")
        tables=call(region,"ec2","describe-route-tables","--filters","Name=vpc-id,Values="+a.vpc)["RouteTables"]
        isolated_routes(tables,a.vpc,[s["SubnetIdentifier"] for s in db["DBSubnetGroup"]["Subnets"]])
        group=one(call(region,"ec2","describe-security-groups","--group-ids",a.security_group),"SecurityGroups")
        if group["VpcId"]!=a.vpc or group["OwnerId"]!=account or group.get("IpPermissions"):
            raise ValueError("Restore ingress must remain closed for metadata review")
        result.update(account=account,region=region,elapsed_observation_seconds=round(clock()-start,2))
        remaining=a.wait_seconds-(clock()-start)
        if result["status"]!="PENDING" or remaining<=0:
            return result
        sleep(min(15,remaining))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("account","protected-account","target","resource-id","vpc","security-group","subnet-group"):
        p.add_argument("--"+arg,required=True)
    p.add_argument("--wait-seconds",type=int,default=0)
    a=p.parse_args()
    try:
        print(json.dumps(poll(a),indent=2))
        return 2
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print("Restore status blocked: "+type(exc).__name__,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
