#!/usr/bin/env python3
"""Local approval of an exact saved plan, not an attestation or cloud executor."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


def private_file(path):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Owned private regular file required")
        return f.read()


def fingerprint(account, region, bucket, key, commit, mode, binary, data):
    if not re.fullmatch(r"[0-9]{12}", account) or region != "us-east-1":
        raise ValueError("Invalid account/region")
    if bucket != "cloudstart-nova-terraform-state-"+account or key != "cloudstart/dev/terraform.tfstate":
        raise ValueError("Unexpected backend")
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or mode not in ("baseline","application","shutdown","resume-network","resume-services"):
        raise ValueError("Invalid release context")
    plan = json.loads(data)
    if plan.get("errored") or plan.get("deferred_changes") or (plan.get("complete") is False and mode!="resume-network") or not isinstance(plan.get("resource_changes"), list):
        raise ValueError("Incomplete plan")
    if mode in ("shutdown","resume-network","resume-services"):
        from ops_plan_guard import check
        if check(mode,plan):
            raise ValueError("Lifecycle contract rejected")
    changes=[]
    for r in plan["resource_changes"]:
        if r["mode"] == "managed" and r["change"]["actions"] != ["no-op"]:
            if not isinstance(r["address"],str) or not all(x in ("create","update","delete","read") for x in r["change"]["actions"]):
                raise ValueError("Invalid change")
            changes.append({"address":r["address"],"actions":r["change"]["actions"]})
    if len({x["address"] for x in changes}) != len(changes):
        raise ValueError("Duplicate managed changes")
    manifest={"account":account,"region":region,"bucket":bucket,"state_key":key,"commit":commit,"mode":mode,
              "plan_sha256":hashlib.sha256(binary).hexdigest(),"json_sha256":hashlib.sha256(data).hexdigest(),
              "changes":changes}
    digest=hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {**manifest,"approval_sha256":digest}


def command(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=60).stdout.strip()


def snapshot(plan_path,json_path,mode):
    account=os.environ["EXPECTED_AWS_ACCOUNT_ID"]
    region=os.environ["AWS_REGION"]
    if command("aws","sts","get-caller-identity","--region",region,"--query","Account","--output","text","--no-cli-pager") != account:
        raise ValueError("AWS identity mismatch")
    commit=command("git","rev-parse","HEAD")
    if command("git","status","--porcelain"):
        raise ValueError("Dirty checkout")
    return fingerprint(account,region,os.environ["TF_STATE_BUCKET"],os.environ["TF_STATE_KEY"],
                       commit,mode,private_file(plan_path),private_file(json_path))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["baseline","application","shutdown","resume-network","resume-services"])
    p.add_argument("plan")
    p.add_argument("json")
    a=p.parse_args()
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError("Interactive terminal required")
        before=snapshot(a.plan,a.json,a.mode)
        print(json.dumps(before,indent=2))
        print("Review the full saved Terraform plan in the private terminal. Sensitive values may be present.")
        # The normal human-readable Terraform output masks sensitive-marked attributes.
        # Do not redirect it to CI logs or shared output.
        subprocess.run(["terraform","show","-no-color",a.plan],check=True,timeout=120)
        phrase="APPROVE "+before["approval_sha256"]
        if input("Type "+phrase+" to approve this exact plan: ") != phrase:
            raise ValueError("Approval not granted")
        if snapshot(a.plan,a.json,a.mode)!=before:
            raise ValueError("Plan or release context changed")
        print("Exact local plan approved. Terraform state staleness checks still apply.")
        return 0
    except (OSError,ValueError,KeyError,TypeError,EOFError,subprocess.SubprocessError) as exc:
        print("Release approval blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
