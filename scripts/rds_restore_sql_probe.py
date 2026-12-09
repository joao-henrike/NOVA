#!/usr/bin/env python3
"""Read-only SQL integrity probe for a dedicated synthetic RDS restore fixture."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from nova_config import load_config
from release_plan_gate import private_file
from rds_restore_review import aws
from rds_restore_execute import one, isolated_routes
from rds_restore_status import inspect

MAX_ROWS=10000

def fixture(seed,count):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",seed) or type(count) is not int or not 1<=count<=MAX_ROWS:
        raise ValueError("Invalid synthetic fixture")
    return [(i,hashlib.sha256(f"NOVA-restore-v1:{seed}:{i}".encode()).hexdigest()) for i in range(1,count+1)]

def digest(rows):
    return hashlib.sha256(json.dumps(rows,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()

def read_fixture(conn,seed,count):
    expected=fixture(seed,count)
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '30s'")
        columns=conn.execute("""SELECT column_name,data_type,is_nullable
          FROM information_schema.columns
          WHERE table_schema='nova_restore_probe' AND table_name='fixture'
          ORDER BY ordinal_position""").fetchall()
        if columns!=[("id","bigint","NO"),("payload","text","NO")]:
            raise ValueError("Fixture schema mismatch")
        keys=conn.execute("""SELECT k.column_name
          FROM information_schema.table_constraints t
          JOIN information_schema.key_column_usage k
          USING (constraint_catalog,constraint_schema,constraint_name,table_catalog,table_schema,table_name)
          WHERE t.table_schema='nova_restore_probe' AND t.table_name='fixture'
            AND t.constraint_type='PRIMARY KEY' ORDER BY k.ordinal_position""").fetchall()
        if keys!=[("id",)]:
            raise ValueError("Fixture primary key mismatch")
        rows=conn.execute("SELECT id,payload FROM nova_restore_probe.fixture ORDER BY id LIMIT 10001").fetchall()
        if rows!=expected:
            raise ValueError("Synthetic fixture data mismatch")
    return {"rows":count,"sha256":digest(rows),"fixture_schema_verified":True,"fixture_data_verified":True,
            "application_data_verified":False,"grafana_history_verified":False}

def check_ingress(group,probe,account,vpc):
    if group["VpcId"]!=vpc or group["OwnerId"]!=account or probe["VpcId"]!=vpc or probe["OwnerId"]!=account or group["GroupId"]==probe["GroupId"]:
        raise ValueError("Probe group scope mismatch")
    tags={x["Key"]:x["Value"] for x in probe.get("Tags",[])}
    if tags.get("Project")!="NOVA" or tags.get("Environment")!="restore-sandbox" or tags.get("Component")!="restore-probe":
        raise ValueError("Dedicated tagged probe group required")
    rules=group["IpPermissions"]
    if len(rules)!=1:
        raise ValueError("Exactly one SQL ingress rule required")
    r=rules[0]
    pairs=r.get("UserIdGroupPairs",[])
    if (r.get("IpProtocol")!="tcp" or r.get("FromPort")!=5432 or r.get("ToPort")!=5432
            or any(r.get(k) for k in ("IpRanges","Ipv6Ranges","PrefixListIds"))
            or len(pairs)!=1 or pairs[0]["GroupId"]!=probe["GroupId"] or pairs[0].get("UserId")!=account):
        raise ValueError("Only dedicated same-account probe SG may access SQL")

def verify_target(a,call=aws):
    cfg=load_config()
    account,region=cfg["EXPECTED_AWS_ACCOUNT_ID"],cfg["AWS_REGION"]
    if (not re.fullmatch(r"[0-9]{12}",a.protected_account) or a.protected_account==account or a.account!=account
            or not re.fullmatch(r"nova-restore-[a-z0-9-]{1,42}",a.target)
            or call(region,"sts","get-caller-identity")["Account"]!=account):
        raise ValueError("Sandbox scope mismatch")
    db=one(call(region,"rds","describe-db-instances","--db-instance-identifier",a.target),"DBInstances")
    info=inspect(db,account,region,a.target,a.resource_id,a.vpc,a.security_group,a.subnet_group)
    if info["status"]!="AVAILABLE_METADATA_ONLY":
        raise ValueError("Restore not available")
    tags={x["Key"]:x["Value"] for x in call(region,"rds","list-tags-for-resource","--resource-name",db["DBInstanceArn"])["TagList"]}
    if tags.get("Project")!="NOVA" or tags.get("Environment")!="restore-sandbox":
        raise ValueError("Restore tags mismatch")
    tables=call(region,"ec2","describe-route-tables","--filters","Name=vpc-id,Values="+a.vpc)["RouteTables"]
    isolated_routes(tables,a.vpc,[x["SubnetIdentifier"] for x in db["DBSubnetGroup"]["Subnets"]])
    groups=call(region,"ec2","describe-security-groups","--group-ids",a.security_group,a.probe_group)["SecurityGroups"]
    by_id={g["GroupId"]:g for g in groups}
    if len(groups)!=2 or set(by_id)!={a.security_group,a.probe_group}:
        raise ValueError("Exact groups required")
    check_ingress(by_id[a.security_group],by_id[a.probe_group],account,a.vpc)
    return info

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("account","protected-account","target","resource-id","vpc","security-group","subnet-group","probe-group","database","user","seed","ca-sha256"):
        p.add_argument("--"+arg,required=True)
    p.add_argument("--count",type=int,required=True)
    p.add_argument("--passfile",type=Path,required=True)
    p.add_argument("--ca-file",type=Path,required=True)
    a=p.parse_args()
    try:
        import psycopg
        if any(k.startswith("PG") for k in os.environ):
            raise ValueError("Remove inherited PG connection environment")
        if not all(re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,62}",v) for v in (a.database,a.user)):
            raise ValueError("Explicit database and role required")
        fixture(a.seed,a.count)
        private_file(a.passfile)
        if hashlib.sha256(a.ca_file.read_bytes()).hexdigest()!=a.ca_sha256:
            raise ValueError("CA digest mismatch")
        before=verify_target(a)
        with psycopg.connect(host=before["endpoint"],port=5432,dbname=a.database,user=a.user,
                             passfile=str(a.passfile.resolve()),sslmode="verify-full",
                             sslrootcert=str(a.ca_file.resolve()),connect_timeout=10,
                             options="-c default_transaction_read_only=on",autocommit=True) as conn:
            result=read_fixture(conn,a.seed,a.count)
        if verify_target(a)!=before:
            raise ValueError("Restore identity changed during probe")
        print(json.dumps({**result,"account":a.account,"resource_id":a.resource_id,
                          "target":a.target,"status":"SYNTHETIC_FIXTURE_VERIFIED",
                          "full_restore_accepted":False,"cleanup_authorized":False},indent=2))
        return 2
    except (ImportError,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
        print("SQL probe blocked: "+type(exc).__name__,file=sys.stderr)
        return 1
    except Exception as exc:
        # Database exception messages can include data. Never print them.
        print("SQL probe blocked: "+type(exc).__name__,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
