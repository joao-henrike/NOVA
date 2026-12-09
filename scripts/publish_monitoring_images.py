#!/usr/bin/env python3
"""Build and optionally publish exact monitoring wrapper images in a sandbox.

Default is local build and AWS metadata reads; --publish requires an interactive
hash approval. Never creates repositories, deletes images, or applies Terraform.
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
import tempfile
from nova_config import load_config

ROOT=Path(__file__).resolve().parents[1]
COMPONENTS={"zabbix-server":"zabbix_server_image","zabbix-web":"zabbix_web_image","grafana":"grafana_image"}
DIGEST=r"sha256:[0-9a-f]{64}"
MEDIA={"application/vnd.docker.distribution.manifest.v2+json","application/vnd.oci.image.manifest.v1+json"}


def sha(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def check_scope(account,protected,region):
    if not all(re.fullmatch(r"[0-9]{12}",x) for x in (account,protected)) or account==protected or region!="us-east-1":
        raise ValueError("Distinct reviewed sandbox required")


def repository(account,region,component):
    name="cloudstart-dev-monitoring-"+component
    return name,f"{account}.dkr.ecr.{region}.amazonaws.com/{name}"


def validate_repo(item,account,region,component):
    name,url=repository(account,region,component)
    if (item.get("registryId")!=account or item.get("repositoryName")!=name or item.get("repositoryUri")!=url
            or item.get("repositoryArn")!=f"arn:aws:ecr:{region}:{account}:repository/{name}"
            or item.get("imageTagMutability")!="IMMUTABLE" or item.get("imageScanningConfiguration",{}).get("scanOnPush") is not True):
        raise ValueError("Repository scope or immutability mismatch")
    return item["repositoryArn"]


def remote_image(response,local_id):
    images=response["images"]
    failures=response["failures"]
    if not images and len(failures)==1 and failures[0]["failureCode"]=="ImageNotFound":
        return None
    if len(images)!=1 or failures:
        raise ValueError("Unexpected ECR manifest response")
    image=images[0]
    digest=image["imageId"]["imageDigest"]
    raw=image["imageManifest"]
    manifest=json.loads(raw)
    if not re.fullmatch(DIGEST,digest) or "sha256:"+hashlib.sha256(raw.encode()).hexdigest()!=digest:
        raise ValueError("Manifest digest mismatch")
    if manifest.get("schemaVersion")!=2 or manifest.get("mediaType") not in MEDIA or manifest.get("config",{}).get("digest")!=local_id:
        raise ValueError("Existing immutable image differs from exact local build")
    return digest


def run(args,env,timeout=120,stdin=None):
    p=subprocess.run(args,cwd=ROOT,env=env,input=stdin,capture_output=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError("Command failed: "+args[0]+" "+args[1])
    return p.stdout


def aws(env,region,*args):
    return json.loads(run(["aws",*args,"--region",region,"--output","json","--no-cli-pager"],env))


def identity(env,region,account):
    if aws(env,region,"sts","get-caller-identity")["Account"]!=account:
        raise ValueError("AWS identity mismatch")


def inspect_remote(env,account,region,component,commit,local_id):
    name,_=repository(account,region,component)
    rows=aws(env,region,"ecr","describe-repositories","--registry-id",account,"--repository-names",name)["repositories"]
    if len(rows)!=1:
        raise ValueError("Exact repository required")
    arn=validate_repo(rows[0],account,region,component)
    response=aws(env,region,"ecr","batch-get-image","--registry-id",account,"--repository-name",name,
                 "--image-ids","imageTag="+commit,"--accepted-media-types",*sorted(MEDIA))
    return {"repository_arn":arn,"config_digest":local_id,"existing_manifest_digest":remote_image(response,local_id)}


def checkout(env,commit):
    if not re.fullmatch(r"[0-9a-f]{40}",commit) or run(["git","rev-parse","HEAD"],env).decode().strip()!=commit or run(["git","status","--porcelain"],env).strip():
        raise ValueError("Exact clean checkout required")


def write_overrides(path,result):
    path=Path(path)
    root=ROOT/".deploy"
    root.mkdir(mode=0o700,exist_ok=True)
    s=root.stat()
    if root.is_symlink() or s.st_uid!=os.getuid() or s.st_mode&0o077 or path.parent.resolve()!=root:
        raise ValueError("Use a new file directly inside private .deploy")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        json.dump(result,f,indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def publish(a):
    if not os.environ.get("NOVA_CONFIG_ENV"):
        raise ValueError("Explicit NOVA_CONFIG_ENV required")
    cfg=load_config()
    account,region=cfg["EXPECTED_AWS_ACCOUNT_ID"],cfg["AWS_REGION"]
    check_scope(a.account,a.protected_account,region)
    if a.account!=account:
        raise ValueError("Selected account mismatch")
    if a.publish and (not a.output or not sys.stdin.isatty() or not sys.stdout.isatty()):
        raise ValueError("Interactive publication and new private output required")
    if a.publish and (Path(a.output).exists() or Path(a.output).is_symlink()):
        raise ValueError("Output already exists")
    env={k:v for k,v in os.environ.items() if not k.startswith("AWS_ENDPOINT_URL")}
    env.update(AWS_REGION=region,AWS_DEFAULT_REGION=region,AWS_PAGER="")
    checkout(env,a.commit)
    identity(env,region,account)
    # Require every repository before building. No automatic repo provisioning.
    for component in COMPONENTS:
        name,_=repository(account,region,component)
        rows=aws(env,region,"ecr","describe-repositories","--registry-id",account,"--repository-names",name)["repositories"]
        if len(rows)!=1:
            raise ValueError("Wrapper repository missing")
        validate_repo(rows[0],account,region,component)
    with tempfile.TemporaryDirectory(prefix="nova-wrapper-") as temp:
        temp=Path(temp)
        context=temp/"context"
        context.mkdir(mode=0o700)
        # Send only the Dockerfile and its reviewed, non-secret Nginx mTLS
        # include. Never send .deploy, certificate material or other repo files.
        dockerfile=context/"Dockerfile"
        dockerfile.write_bytes((ROOT/"monitoring/Dockerfile.readonly").read_bytes())
        nginx_config = ROOT/"monitoring/nginx/zabbix-web-mtls-server-ssl.conf"
        if not nginx_config.is_file() or nginx_config.is_symlink():
            raise ValueError("Reviewed Zabbix Web TLS configuration is missing")
        nginx_target = context/"monitoring/nginx/zabbix-web-mtls-server-ssl.conf"
        nginx_target.parent.mkdir(mode=0o700, parents=True)
        nginx_target.write_bytes(nginx_config.read_bytes())
        local={}
        for component in COMPONENTS:
            tag=repository(account,region,component)[1]+":"+a.commit
            run(["docker","build","--pull","--platform","linux/amd64","--target",component,
                 "--label","org.opencontainers.image.revision="+a.commit,"-t",tag,str(context)],env,timeout=1800)
            image=json.loads(run(["docker","image","inspect",tag],env))[0]
            if (not re.fullmatch(DIGEST,image["Id"]) or image["Architecture"]!="amd64" or image["Os"]!="linux"
                    or image["Config"]["Labels"].get("org.opencontainers.image.revision")!=a.commit):
                raise ValueError("Local image metadata mismatch")
            # Use the same contract as the isolated runtime test.
            run(["python3","scripts/check-monitoring-volume-contract.py",component],env,
                stdin=json.dumps(image["Config"]["Volumes"]).encode())
            local[component]=image["Id"]
        details={c:inspect_remote(env,account,region,c,a.commit,local[c]) for c in COMPONENTS}
        approval={"account":account,"protected_account":a.protected_account,"region":region,
                  "commit":a.commit,"images":details}
        digest=sha(approval)
        print(json.dumps({**approval,"approval_sha256":digest,"status":"PREVIEW_ONLY",
                          "provenance_attested":False},indent=2))
        if not a.publish:
            return 2
        if input("Type PUBLISH "+digest+": ")!="PUBLISH "+digest:
            raise ValueError("Publication not approved")
        checkout(env,a.commit)
        identity(env,region,account)
        if {c:inspect_remote(env,account,region,c,a.commit,local[c]) for c in COMPONENTS}!=details:
            raise ValueError("Remote state changed; new approval required")
        docker_env={**env,"DOCKER_CONFIG":str(temp/"docker-config")}
        Path(docker_env["DOCKER_CONFIG"]).mkdir(mode=0o700)
        registry=f"{account}.dkr.ecr.{region}.amazonaws.com"
        password=run(["aws","ecr","get-login-password","--region",region],env)
        run(["docker","login","--username","AWS","--password-stdin",registry],docker_env,stdin=password)
        del password
        result={"monitoring_readonly_candidate":True,"monitoring_readonly_repositories":True,
                "monitoring_protected_account_id":a.protected_account}
        for component,field in COMPONENTS.items():
            identity(env,region,account)
            tag=repository(account,region,component)[1]+":"+a.commit
            if json.loads(run(["docker","image","inspect",tag],env))[0]["Id"]!=local[component]:
                raise ValueError("Local tag changed")
            current=inspect_remote(env,account,region,component,a.commit,local[component])
            if current["existing_manifest_digest"] is None:
                run(["docker","push",tag],docker_env,timeout=1800)
                current=inspect_remote(env,account,region,component,a.commit,local[component])
            if current["existing_manifest_digest"] is None:
                raise ValueError("Published manifest unavailable")
            result[field]=repository(account,region,component)[1]+"@"+current["existing_manifest_digest"]
        write_overrides(a.output,result)
        print(json.dumps({"status":"PUBLISHED_VERIFIED_CONFIG","overrides":str(a.output),
                          "approval_sha256":digest,"provenance_attested":False,"fargate_verified":False},indent=2))
        return 0


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account",required=True)
    p.add_argument("--protected-account",required=True)
    p.add_argument("--commit",required=True)
    p.add_argument("--publish",action="store_true")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    os.umask(0o077)
    try:
        return publish(a)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as exc:
        print("Wrapper build/publication blocked or incomplete: "+type(exc).__name__+
              ". Inspect exact immutable tags before retrying.",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
