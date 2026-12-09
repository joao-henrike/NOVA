#!/usr/bin/env python3
"""Scheduled NOVA operations on a persistent Linux host. No infrastructure mutations."""
import argparse
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ACTIONS=("collect","backup","probe")
KEYS={"account","commit","repository","account_config","data_directory","backup_directory","evidence_directory","alb","domain","max_backups"}

def private_file(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
            raise ValueError("Private owned file required")
        return stream.read()

def owned_directory(path):
    p=Path(path)
    if not p.is_absolute() or p.is_symlink() or p.resolve()!=p:
        raise ValueError("Absolute canonical directory required")
    st=p.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)!=0o700:
        raise ValueError("Private owned directory required")
    return p

def parse_config(raw):
    c=json.loads(raw)
    if not isinstance(c,dict) or set(c)!=KEYS:
        raise ValueError("Exact scheduled configuration fields required")
    if not re.fullmatch(r"[0-9]{12}",c["account"]) or not re.fullmatch(r"[0-9a-f]{40}",c["commit"]):
        raise ValueError("Invalid account/commit")
    if type(c["max_backups"]) is not int or not 1<=c["max_backups"]<=365:
        raise ValueError("Backup count ceiling required")
    for key in ("repository","account_config","data_directory","backup_directory","evidence_directory"):
        p=Path(c[key])
        if not p.is_absolute() or p.resolve()!=p:
            raise ValueError("Use absolute canonical paths")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]+\.elb\.amazonaws\.com",c["alb"]) or ".." in c["alb"]:
        raise ValueError("Approved ALB hostname required")
    if c["domain"] is not None and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]+[A-Za-z0-9]",c["domain"]) or ".." in c["domain"] or "." not in c["domain"]):
        raise ValueError("Invalid approved HTTPS domain")
    return c

def metadata(raw,account):
    values={}
    for line in raw.decode().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k,sep,v=line.partition("=")
        if not sep or k in values:
            raise ValueError("Invalid account config")
        values[k]=v.strip()
    if (values.get("EXPECTED_AWS_ACCOUNT_ID")!=account or values.get("AWS_REGION")!="us-east-1"
            or values.get("TF_STATE_BUCKET")!="cloudstart-nova-terraform-state-"+account
            or values.get("TF_STATE_KEY")!="cloudstart/dev/terraform.tfstate"):
        raise ValueError("Account scope mismatch")

def run(args,repo,env,timeout=60):
    return subprocess.run(args,cwd=repo,env=env,capture_output=True,timeout=timeout)

def exact_checkout(repo,c,env):
    rev=run(["git","rev-parse","HEAD"],repo,env)
    status=run(["git","status","--porcelain"],repo,env)
    if rev.returncode or status.returncode or rev.stdout.decode().strip()!=c["commit"] or status.stdout.strip():
        raise ValueError("Exact clean checkout required")

def write_latest(directory,action,data):
    target=directory/(action+"-latest.json")
    with tempfile.NamedTemporaryFile(dir=directory,prefix="."+action+"-",delete=False) as stream:
        temp=Path(stream.name)
        try:
            stream.write((json.dumps(data,sort_keys=True,indent=2)+"\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp,target)
        finally:
            temp.unlink(missing_ok=True)

def backup_path(root,limit,now):
    # Never delete backups automatically; stop before exceeding the reviewed
    # count, including incomplete backup attempts.
    entries=list(root.iterdir())
    if len(entries)>=limit:
        raise ValueError("Backup ceiling reached; review retention")
    return root/("backup-"+now.strftime("%Y%m%dT%H%M%S%fZ"))

def execute(action,c):
    repo=Path(c["repository"])
    data,backups,evidence=(owned_directory(c[k]) for k in ("data_directory","backup_directory","evidence_directory"))
    if len({data,backups,evidence})!=3 or any(a.is_relative_to(b) for a in (data,backups,evidence) for b in (data,backups,evidence) if a!=b):
        raise ValueError("Separate non-nested durable directories required")
    if any(p.is_relative_to(repo) for p in (data,backups,evidence)):
        raise ValueError("Durable data must be outside checkout")
    metadata(private_file(c["account_config"]),c["account"])
    env={k:v for k,v in os.environ.items() if not k.startswith(("AWS_ENDPOINT_URL","NOVA_","TF_","GIT_","PYTHON"))}
    # Prefer an instance/workload role. Do not copy long-lived access keys
    # into configuration, service units, or child environments.
    if any(env.get(k) for k in ("AWS_ACCESS_KEY_ID","AWS_SECRET_ACCESS_KEY","AWS_SESSION_TOKEN","AWS_SECURITY_TOKEN")):
        raise ValueError("Use host workload identity, not injected AWS keys")
    env.update(NOVA_CONFIG_ENV=c["account_config"],NOVA_FINOPS_DB=str(data/"data.sqlite3"),
               AWS_REGION="us-east-1",AWS_DEFAULT_REGION="us-east-1",AWS_PAGER="",PYTHONDONTWRITEBYTECODE="1")
    now=dt.datetime.now(dt.timezone.utc)
    lock_path=evidence/(action+".lock")
    fd=os.open(lock_path,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    with os.fdopen(fd,"wb") as lock:
        st=os.fstat(lock.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
            raise ValueError("Private lock required")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result={"action":action,"account":c["account"],"commit":c["commit"],"started_utc":now.isoformat(),
                "status":"FAIL","account_verified":False}
        try:
            exact_checkout(repo,c,env)
            if action=="collect":
                identity=run(["aws","sts","get-caller-identity","--query","Account","--output","text","--region","us-east-1","--no-cli-pager"],repo,env)
                if identity.returncode or identity.stdout.decode().strip()!=c["account"]:
                    raise ValueError("AWS account mismatch")
                result["account_verified"]=True
                p=run(["bash","finops/collect-once.sh"],repo,env,timeout=660)
                result["status"]={0:"PASS",2:"PARTIAL"}.get(p.returncode,"FAIL")
            elif action=="backup":
                dest=backup_path(backups,c["max_backups"],now)
                args=["python3","finops/finops_backup.py"]
                scope=["--account",c["account"],"--directory",str(dest),"--source",str(data/"data.sqlite3")]
                p=run(args+["backup"]+scope,repo,env,timeout=300)
                if p.returncode:
                    raise ValueError("Backup failed")
                p=run(args+["verify"]+scope,repo,env,timeout=180)
                if p.returncode:
                    raise ValueError("Backup verification failed")
                info=json.loads(p.stdout)
                if info["account"]!=c["account"] or info["region"]!="us-east-1" or not re.fullmatch(r"[0-9a-f]{64}",info["sha256"]):
                    raise ValueError("Backup evidence mismatch")
                result.update(status="PASS",backup=dest.name,sha256=info["sha256"],local_database_scope_verified=True)
            else:
                args=["python3","scripts/grafana_external_probe.py","--alb",c["alb"]]
                if c["domain"]:
                    args+=["--domain",c["domain"]]
                p=run(args,repo,env,timeout=240)
                if p.stdout:
                    info=json.loads(p.stdout)
                    rows=info["results"]
                    if not rows or any(type(r["pass"]) is not bool for r in rows):
                        raise ValueError("Invalid probe results")
                    result.update(probe_checks=len(rows),probe_failures=sum(not r["pass"] for r in rows),
                                  transport=info["scheme"],probe_scope="one external originating network",
                                  status="PASS" if p.returncode==0 and info["status"]=="PASS" and all(r["pass"] for r in rows) else "FAIL")
                # No AWS API required for the independent public probe.
            exact_checkout(repo,c,env)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
            result.update(status="FAIL",error=type(exc).__name__)
        result["finished_utc"]=dt.datetime.now(dt.timezone.utc).isoformat()
        write_latest(evidence,action,result)
        print(json.dumps(result,sort_keys=True))
        return {"PASS":0,"PARTIAL":2,"FAIL":1}[result["status"]]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=ACTIONS)
    p.add_argument("--config",type=Path,required=True)
    a=p.parse_args()
    os.umask(0o077)
    try:
        return execute(a.action,parse_config(private_file(a.config)))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        print("Scheduled operation blocked: "+type(exc).__name__,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
