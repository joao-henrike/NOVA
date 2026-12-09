#!/usr/bin/env python3
"""Plan an existing NOVA dev environment without provisioning secrets or images.

Reads state and metadata. Terraform may take/release the normal temporary S3 lock.
No apply, imports, ECR pushes, secret creation, reads of secret payloads by this
script, or credential rotation. Terraform refresh may read sensitive state.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from nova_config import load_config
from release_plan_gate import private_file, fingerprint

ROOT=Path(__file__).resolve().parents[1]
ARN_FIELDS={
    "db_runtime_secret_arn":"cloudstart-dev/database/runtime",
    "db_migrator_secret_arn":"cloudstart-dev/database/migrator",
    "backend_auth_secret_arn":"cloudstart-dev/backend/authentication",
}
REQUIRED=set(ARN_FIELDS)|{"grafana_admin_password","frontend_image_tag","backend_image_tag"}
OPTIONAL={"acm_certificate_arn","alb_domain_name","frontend_image_digest","backend_image_digest"}


def validate_inputs(values,account,region):
    if not isinstance(values,dict) or not REQUIRED <= set(values) or set(values)-REQUIRED-OPTIONAL:
        raise ValueError("Expected only explicit existing application inputs")
    if not isinstance(values["grafana_admin_password"],str) or len(values["grafana_admin_password"])<12:
        raise ValueError("Existing Grafana password required")
    for key,name in ARN_FIELDS.items():
        if not re.fullmatch(re.escape(f"arn:aws:secretsmanager:{region}:{account}:secret:{name}-")+r"[A-Za-z0-9]{6}",values[key]):
            raise ValueError("Secret scope mismatch")
    for component in ("frontend","backend"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}",values[component+"_image_tag"]):
            raise ValueError("Invalid image tag")
        digest=values.get(component+"_image_digest","")
        if digest and not re.fullmatch(r"sha256:[0-9a-f]{64}",digest):
            raise ValueError("Invalid image digest")
    cert,domain=values.get("acm_certificate_arn",""),values.get("alb_domain_name","")
    if bool(cert)!=bool(domain):
        raise ValueError("TLS pair required")
    if cert and (not re.fullmatch(re.escape(f"arn:aws:acm:{region}:{account}:certificate/")+r"[0-9a-f-]{36}",cert)
                 or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?",domain)):
        raise ValueError("TLS scope mismatch")
    return values


def run(args, env, timeout=180, valid=(0,)):
    p=subprocess.run(args,cwd=ROOT,env=env,capture_output=True,timeout=timeout)
    if p.returncode not in valid:
        raise RuntimeError("Command failed: "+args[0]+" "+args[1])
    return p


def aws(env,*args):
    return json.loads(run(["aws",*args,"--region",env["AWS_REGION"],"--output","json","--no-cli-pager"],env,timeout=60).stdout)


def state_head(env):
    r=aws(env,"s3api","head-object","--bucket",env["TF_STATE_BUCKET"],"--key",env["TF_STATE_KEY"],
          "--expected-bucket-owner",env["EXPECTED_AWS_ACCOUNT_ID"])
    if not r.get("VersionId") or r["VersionId"]=="null" or not r.get("ETag"):
        raise ValueError("Versioned canonical state required")
    return {"version":r["VersionId"],"etag":r["ETag"]}


def write(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def environment(cfg):
    env={k:v for k,v in os.environ.items() if not k.startswith(("TF_","AWS_ENDPOINT_URL"))}
    for k in ("AWS_REGION","EXPECTED_AWS_ACCOUNT_ID","TF_STATE_BUCKET","TF_STATE_KEY","LEGACY_TF_STATE_KEYS"):
        env[k]=cfg[k]
    env.update(AWS_DEFAULT_REGION=cfg["AWS_REGION"],AWS_PAGER="",TF_IN_AUTOMATION="1",TF_INPUT="0")
    return env


def prepare(a):
    if not os.environ.get("NOVA_CONFIG_ENV"):
        raise ValueError("Explicit NOVA_CONFIG_ENV required")
    cfg=load_config()
    account,region=cfg["EXPECTED_AWS_ACCOUNT_ID"],cfg["AWS_REGION"]
    if a.account!=account or cfg["TF_STATE_BUCKET"]!="cloudstart-nova-terraform-state-"+account or cfg["TF_STATE_KEY"]!="cloudstart/dev/terraform.tfstate":
        raise ValueError("Canonical account scope mismatch")
    if cfg["LEGACY_TF_STATE_KEYS"]!="cloudstart/redeploy-2026-10-08/terraform.tfstate,cloudstart/terraform.tfstate":
        raise ValueError("Unexpected legacy key inventory")
    env=environment(cfg)
    commit=run(["git","rev-parse","HEAD"],env).stdout.decode().strip()
    if a.commit!=commit or run(["git","status","--porcelain"],env).stdout.strip():
        raise ValueError("Exact clean checkout required")
    for pattern in ("terraform.tfvars","terraform.tfvars.json","*.auto.tfvars","*.auto.tfvars.json",
                    "override.tf","override.tf.json","*_override.tf","*_override.tf.json"):
        if list(ROOT.glob(pattern)):
            raise ValueError("Unexpected implicit Terraform inputs")
    if aws(env,"sts","get-caller-identity")["Account"]!=account:
        raise ValueError("AWS account mismatch")
    inputs=validate_inputs(json.loads(private_file(a.inputs)),account,region)
    for key,name in ARN_FIELDS.items():
        s=aws(env,"secretsmanager","describe-secret","--secret-id",inputs[key])
        if s.get("ARN")!=inputs[key] or s.get("Name")!=name or s.get("DeletedDate"):
            raise ValueError("Existing secret metadata mismatch")
    digests={}
    for component in ("frontend","backend"):
        name="cloudstart-dev-"+component
        repos=aws(env,"ecr","describe-repositories","--repository-names",name,"--registry-id",account)["repositories"]
        if len(repos)!=1 or repos[0]["imageTagMutability"]!="IMMUTABLE":
            raise ValueError("Immutable ECR required")
        images=aws(env,"ecr","describe-images","--repository-name",name,"--registry-id",account,
                   "--image-ids","imageTag="+inputs[component+"_image_tag"])["imageDetails"]
        if len(images)!=1 or not re.fullmatch(r"sha256:[0-9a-f]{64}",images[0]["imageDigest"]):
            raise ValueError("Existing image not verified")
        digests[component]=images[0]["imageDigest"]
        if inputs.get(component+"_image_digest") not in (None,"",digests[component]):
            raise ValueError("Reviewed digest differs from immutable tag")
    before=state_head(env)
    # Ownership preflight reads state privately and does not mutate it.
    run(["python3","scripts/check-cloud-state-ownership.py"],env,timeout=300)
    out=a.directory.resolve()
    private_root=ROOT/".deploy"
    if not out.is_relative_to(private_root) or out==private_root:
        raise ValueError("Evidence must be in a new private .deploy subdirectory")
    private_root.mkdir(mode=0o700,exist_ok=True)
    st=private_root.stat()
    if private_root.is_symlink() or st.st_uid!=os.getuid() or st.st_mode & 0o077:
        raise ValueError("Private .deploy directory required")
    out.mkdir(mode=0o700,exist_ok=False)
    env["TF_DATA_DIR"]=str(out/"terraform-data")
    env["TF_CLI_CONFIG_FILE"]=str(out/"terraform.rc")
    write(out/"terraform.rc",b"")
    # Inputs are private and deliberately copied only into the protected directory.
    values=out/"review.tfvars.json"
    write(values,json.dumps(inputs).encode())
    binary=out/"review.tfplan"
    data=out/"review.tfplan.json"
    try:
        run(["terraform","init","-reconfigure","-input=false","-no-color","-lockfile=readonly",
             "-backend-config=bucket="+cfg["TF_STATE_BUCKET"],"-backend-config=region="+region,
             "-backend-config=key="+cfg["TF_STATE_KEY"]],env,timeout=600)
        p=run(["terraform","plan","-refresh=true","-lock=true","-lock-timeout=60s","-input=false","-no-color",
               "-detailed-exitcode","-var-file=config/dev.tfvars","-var-file="+str(values),
               "-var=deploy_application=true","-var=start_application_services=false","-out="+str(binary)],env,timeout=900,valid=(0,2))
        os.chmod(binary,0o600)
        write(data,run(["terraform","show","-json",str(binary)],env,timeout=180).stdout)
        guard=run(["bash","scripts/check-application-plan.sh",str(data)],env,valid=(0,1),timeout=180)
        if state_head(env)!=before or aws(env,"sts","get-caller-identity")["Account"]!=account:
            raise ValueError("State or identity changed during review")
        info=fingerprint(account,region,cfg["TF_STATE_BUCKET"],cfg["TF_STATE_KEY"],commit,"application",
                         private_file(binary),private_file(data))
        result={**info,"state_version":before,"image_digests_observed":digests,"guard_passed":guard.returncode==0,
                "status":"REVIEW_REQUIRED" if guard.returncode==0 else "BLOCKED",
                "provenance_verified":False,"apply_authorized":False,"aws_apply_performed":False}
        write(out/"report.json",json.dumps(result,indent=2).encode())
        print(json.dumps(result,indent=2))
        print("Private evidence: "+str(out))
        return 2 if guard.returncode==0 else 1
    finally:
        values.unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account",required=True)
    p.add_argument("--commit",required=True)
    p.add_argument("--inputs",type=Path,required=True)
    p.add_argument("--directory",type=Path,required=True)
    a=p.parse_args()
    os.umask(0o077)
    try:
        return prepare(a)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as exc:
        print("Release review blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
