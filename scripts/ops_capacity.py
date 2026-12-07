#!/usr/bin/env python3
"""Account-bound local capacity snapshot and guarded restoration."""
import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import subprocess
import sys
import time
from nova_config import load_config

COMPONENTS=("frontend","backend","monitoring")
FLAGS=("DynamicScalingInSuspended","DynamicScalingOutSuspended","ScheduledScalingSuspended")
CLUSTER="cloudstart-dev-cluster"


def aws(region,*args):
    p=subprocess.run(["aws",*args,"--region",region,"--output","json","--no-cli-pager"],capture_output=True,text=True,check=True,timeout=60)
    return json.loads(p.stdout) if p.stdout.strip() else {}


def validate(p,account,region):
    if p["account"]!=account or p["region"]!=region or set(p["services"])!=set(COMPONENTS):
        raise ValueError("Capacity scope mismatch")
    for component,r in p["services"].items():
        if type(r["desired"]) is not int or not 0<=r["desired"]<=100 or not re.fullmatch(re.escape(f"arn:aws:ecs:{region}:{account}:task-definition/cloudstart-dev-{component}:")+r"[1-9][0-9]*",r["revision"]):
            raise ValueError("Invalid capacity or revision")
        if component=="monitoring":
            if r["desired"] not in (0,1):
                raise ValueError("Monitoring singleton")
        elif (type(r["minimum"]) is not int or type(r["maximum"]) is not int or
              not 0<=r["minimum"]<=r["desired"]<=r["maximum"]<=100 or
              set(r["suspended"])!=set(FLAGS) or any(type(v) is not bool for v in r["suspended"].values())):
            raise ValueError("Invalid autoscaling contract")


def collect(region,account,call=aws):
    if call(region,"sts","get-caller-identity")["Account"]!=account:
        raise ValueError("Account mismatch")
    names=["cloudstart-dev-"+x for x in COMPONENTS]
    result=call(region,"ecs","describe-services","--cluster",CLUSTER,"--services",*names)
    if result.get("failures") or {s["serviceName"] for s in result["services"]}!=set(names):
        raise ValueError("Missing services")
    rows={}
    for s in result["services"]:
        component=s["serviceName"].split("-")[-1]
        if s["status"]!="ACTIVE" or s["pendingCount"]!=0 or s["runningCount"]!=s["desiredCount"] or len(s["deployments"])!=1 or s["deployments"][0].get("rolloutState")!="COMPLETED":
            raise ValueError("Services must be stable")
        row={"desired":s["desiredCount"],"revision":s["taskDefinition"]}
        if component!="monitoring":
            resource="service/"+CLUSTER+"/"+s["serviceName"]
            targets=call(region,"application-autoscaling","describe-scalable-targets","--service-namespace","ecs","--resource-ids",resource,"--scalable-dimension","ecs:service:DesiredCount")["ScalableTargets"]
            if len(targets)!=1 or targets[0]["ResourceId"]!=resource:
                raise ValueError("Missing exact scaling target")
            t=targets[0]
            row.update(minimum=t["MinCapacity"],maximum=t["MaxCapacity"],suspended={k:t["SuspendedState"][k] for k in FLAGS})
        rows[component]=row
    p={"account":account,"region":region,"services":rows}
    validate(p,account,region)
    return p


def digest(p):
    return hashlib.sha256(json.dumps(p,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def save(path,p):
    with path.open("x",encoding="utf-8") as f:
        os.fchmod(f.fileno(),0o600)
        json.dump({"payload":p,"sha256":digest(p)},f)
        f.flush()
        os.fsync(f.fileno())


def load(path,account,region):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"r",encoding="utf-8") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077:
            raise ValueError("Private owned snapshot required")
        e=json.load(f)
    p=e["payload"]
    if e["sha256"]!=digest(p):
        raise ValueError("Snapshot changed")
    validate(p,account,region)
    return p


def assert_stopped(p,current):
    for component,r in current["services"].items():
        if r["desired"]!=0:
            raise ValueError("Resume requires all services stopped; partial restoration needs manual review")
        if component!="monitoring":
            if r["revision"]!=p["services"][component]["revision"] or r["minimum"]!=0 or not all(r["suspended"].values()):
                raise ValueError("Stopped application revision or scaling suspension mismatch")
    return True


def restore(p,call=aws):
    region,account=p["region"],p["account"]
    current=collect(region,account,call)
    assert_stopped(p,current)
    for component in ("frontend","backend"):
        if current["services"][component]["revision"]!=p["services"][component]["revision"]:
            raise ValueError("Application revision changed")
    for component in ("backend","frontend","monitoring"):
        r=p["services"][component]
        service="cloudstart-dev-"+component
        if component!="monitoring":
            resource="service/"+CLUSTER+"/"+service
            base=["application-autoscaling","register-scalable-target","--service-namespace","ecs","--resource-id",resource,"--scalable-dimension","ecs:service:DesiredCount"]
            call(region,*base,"--min-capacity","0","--max-capacity",str(r["maximum"]),"--suspended-state",json.dumps(dict.fromkeys(FLAGS,True)))
        call(region,"ecs","update-service","--cluster",CLUSTER,"--service",service,"--desired-count",str(r["desired"]))
        if component!="monitoring":
            call(region,*base,"--min-capacity",str(r["minimum"]),"--max-capacity",str(r["maximum"]),"--suspended-state",json.dumps(r["suspended"]))


def check(p,current):
    for component,r in p["services"].items():
        c=current["services"][component]
        if component=="monitoring":
            if c["desired"]!=r["desired"]:
                raise ValueError("Monitoring capacity mismatch")
        elif (c["revision"]!=r["revision"] or any(c[k]!=r[k] for k in ("minimum","maximum","suspended"))
              or not r["minimum"]<=c["desired"]<=r["maximum"]):
            raise ValueError("Application capacity mismatch")
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["capture","verify","assert-stopped","restore","check","all-running","archive"])
    parser.add_argument("--account",required=True)
    parser.add_argument("--file",type=Path,required=True)
    parser.add_argument("--confirm")
    a=parser.parse_args()
    os.umask(0o077)
    try:
        config=load_config()
        account,region=config["EXPECTED_AWS_ACCOUNT_ID"],config["AWS_REGION"]
        if a.account!=account or aws(region,"sts","get-caller-identity")["Account"]!=account:
            raise ValueError("Wrong AWS account")
        if a.action=="capture":
            save(a.file,collect(region,account))
        else:
            p=load(a.file,account,region)
            if a.action=="restore":
                if a.confirm!="RESUME cloudstart-dev "+account:
                    raise ValueError("Exact resume confirmation required")
                restore(p)
            elif a.action=="assert-stopped":
                assert_stopped(p,collect(region,account))
            elif a.action=="check":
                check(p,collect(region,account))
            elif a.action=="all-running":
                return 0 if all(r["desired"]>0 for r in p["services"].values()) else 3
            elif a.action=="archive":
                check(p,collect(region,account))
                dest=a.file.with_name(a.file.name+".completed-"+str(time.time_ns()))
                os.link(a.file,dest)
                a.file.unlink()
        print("Capacity "+a.action+" passed")
        return 0
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        print("Capacity operation blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
