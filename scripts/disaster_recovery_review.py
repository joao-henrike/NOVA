#!/usr/bin/env python3
"""Read-only RDS disaster-recovery inventory; no database connections or restore."""
import argparse
import datetime as dt
import json
import math
import re
import subprocess
import sys
from nova_config import load_config
from secret_rotation_review import aws

NAMES=("cloudstart-dev-db","cloudstart-dev-monitoring-db")


def stamp(value):
    parsed=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    return parsed


def inspect_db(db, snapshots, account, region, now, rpo, min_retention):
    name=db["DBInstanceIdentifier"]
    prefix=f"arn:aws:rds:{region}:{account}:db:"
    if name not in NAMES or db["DBInstanceArn"]!=prefix+name or not db.get("DbiResourceId"):
        raise ValueError("Database scope mismatch")
    if db["Engine"]!="postgres" or not db["StorageEncrypted"] or db["PubliclyAccessible"]:
        raise ValueError("Database security mismatch")
    earliest=db.get("EarliestRestorableTime")
    latest=db.get("LatestRestorableTime")
    earliest=stamp(earliest) if earliest else None
    latest=stamp(latest) if latest else None
    age=(now-latest).total_seconds()/60 if latest else None
    # RDS DescribeDBInstances may omit earliest; don't infer a complete window.
    window_ok=earliest is not None and latest is not None and earliest<=latest<=now
    eligible=[]
    for s in snapshots:
        if (s.get("DBInstanceIdentifier")==name and s.get("DbiResourceId")==db["DbiResourceId"]
                and s.get("SnapshotType")=="manual" and s.get("Status")=="available"
                and s.get("Encrypted") is True and s.get("DBSnapshotArn","").startswith(f"arn:aws:rds:{region}:{account}:snapshot:")
                and s.get("SnapshotCreateTime")):
            created=stamp(s["SnapshotCreateTime"])
            if created<=now:
                eligible.append(created)
    snapshot_age=(now-max(eligible)).total_seconds()/60 if eligible else None
    checks={"available":db["DBInstanceStatus"]=="available",
            "retention":db["BackupRetentionPeriod"]>=min_retention,
            "latest_recovery_point":age is not None and 0<=age<=rpo,
            "manual_snapshot":bool(eligible)}
    return {"database":name,"checks":checks,"status":"REVIEW_REQUIRED" if all(checks.values()) else "BLOCKED",
            "latest_recovery_point_age_minutes":round(age,2) if age is not None and age>=0 else None,
            "pitr_window_verified":window_ok,"manual_snapshots":len(eligible),
            "latest_manual_snapshot_age_minutes":round(snapshot_age,2) if snapshot_age is not None else None,
            "multi_az":db.get("MultiAZ") is True,"deletion_protection":db.get("DeletionProtection") is True,
            "actual_rto_verified":False,"actual_rpo_verified":False,"restored_data_verified":False}


def review(account, region, rpo, min_retention, call=aws, now=None):
    if not math.isfinite(rpo) or rpo<=0 or not 1<=min_retention<=35:
        raise ValueError("Invalid recovery objective")
    if call(region,"sts","get-caller-identity")["Account"]!=account:
        raise ValueError("Account mismatch")
    now=now or dt.datetime.now(dt.timezone.utc)
    results=[]
    for name in NAMES:
        dbs=call(region,"rds","describe-db-instances","--db-instance-identifier",name)["DBInstances"]
        if len(dbs)!=1 or dbs[0]["DBInstanceIdentifier"]!=name:
            raise ValueError("Missing exact database")
        snapshots=call(region,"rds","describe-db-snapshots","--db-instance-identifier",name,"--snapshot-type","manual")["DBSnapshots"]
        results.append(inspect_db(dbs[0],snapshots,account,region,now,rpo,min_retention))
    return {"account":account,"region":region,"utc":now.isoformat(),"rpo_objective_minutes":rpo,
            "min_retention_days":min_retention,"databases":results,
            "status":"BLOCKED" if any(x["status"]=="BLOCKED" for x in results) else "REVIEW_REQUIRED",
            "restore_performed":False,"note":"Backup metadata is not proof of recoverability or measured RTO/RPO."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account",required=True)
    p.add_argument("--rpo-minutes",type=float,required=True)
    p.add_argument("--min-retention-days",type=int,required=True)
    a=p.parse_args()
    try:
        c=load_config()
        if a.account!=c["EXPECTED_AWS_ACCOUNT_ID"]:
            raise ValueError("Selected account mismatch")
        result=review(a.account,c["AWS_REGION"],a.rpo_minutes,a.min_retention_days)
        print(json.dumps(result,indent=2))
        return 1 if result["status"]=="BLOCKED" else 2
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print("DR review blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
