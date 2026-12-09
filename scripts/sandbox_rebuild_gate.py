#!/usr/bin/env python3
"""Fresh sandbox rebuild review, never an apply or destructive rebuild executor."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from nova_config import load_config
from release_plan_gate import private_file
import nova_state_recovery as recovery
from sandbox_acceptance import scope, budget_check, checkout_identity, summary

ROOT=Path(__file__).resolve().parents[1]
REQUIRED={"aws_vpc.this","aws_ecs_cluster.this","aws_db_instance.this",
          "aws_db_instance.monitoring","aws_ecr_repository.frontend","aws_ecr_repository.backend"}
PREFLIGHT={"monthly_budget","state_bucket_protection","state_backend_security","checkout_unchanged"}

def prior_resources(module):
    return list(module.get("resources",[]))+[r for m in module.get("child_modules",[]) for r in prior_resources(m)]

def create_plan(plan):
    if (plan.get("complete") is not True or plan.get("errored") or plan.get("deferred_changes")
            or plan.get("applyable") is not True or not isinstance(plan.get("resource_changes"),list)):
        raise ValueError("Require complete applyable normal plan")
    values=plan.get("prior_state",{}).get("values",{})
    if any(r.get("mode")=="managed" for r in prior_resources(values.get("root_module",{}))):
        raise ValueError("Not a fresh sandbox plan")
    variables=plan["variables"]
    for key,value in {"project_name":"cloudstart","environment":"dev","aws_region":"us-east-1","deploy_application":False}.items():
        if variables[key]["value"]!=value:
            raise ValueError("Require initial baseline profile")
    addresses=set()
    for r in plan["resource_changes"]:
        address=r["address"]
        if not isinstance(address,str) or address in addresses or r.get("previous_address") or r["change"].get("importing"):
            raise ValueError("Unexpected move, import or duplicate")
        addresses.add(address)
        c=r["change"]
        if r["mode"]=="managed":
            if c["actions"]!=["create"] or c.get("before") is not None or not isinstance(c.get("after"),dict):
                raise ValueError("Only new managed resources allowed")
        elif r["mode"]!="data" or c["actions"] not in (["read"],["no-op"]):
            raise ValueError("Unexpected data action")
    managed=sorted(r["address"] for r in plan["resource_changes"] if r["mode"]=="managed")
    if not REQUIRED<=set(managed) or len(managed)>250:
        raise ValueError("Unexpected baseline inventory")
    return managed

def preflight(raw,expected,account,protected,commit,now):
    if not re.fullmatch(r"[0-9a-f]{64}",expected) or hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError("Preflight hash mismatch")
    p=json.loads(raw)
    if (p["schema"]!=2 or p["phase"]!="preflight" or p["account"]!=account
            or p["protected_account"]!=protected or p["region"]!="us-east-1" or p["commit"]!=commit):
        raise ValueError("Preflight scope mismatch")
    timestamp=dt.datetime.fromisoformat(p["utc"])
    if not 0 <= (now-timestamp).total_seconds() <=3600:
        raise ValueError("Preflight stale")
    checks=p["checks"]
    rows={r["check"]:r["status"] for r in checks}
    if len(rows)!=len(checks) or any(rows.get(k)!="PASS" for k in PREFLIGHT):
        raise ValueError("Mandatory preflight checks not passed")
    totals,overall=summary(checks)
    if p["totals"]!=totals or p["overall"]!=overall or totals["FAIL"] or totals["WARN"]:
        raise ValueError("Preflight failed or inconsistent")
    return {"preflight_sha256":expected,"preflight_utc":p["utc"]}

def empty_states(states):
    if any(list(recovery.managed(state)) for state in states.values()):
        raise ValueError("Existing managed state requires separate reconciliation, not fresh rebuild")

def review(a):
    if not os.environ.get("NOVA_CONFIG_ENV"):
        raise ValueError("Explicit NOVA_CONFIG_ENV required")
    cfg=load_config()
    account,region,bucket=recovery.config_scope(cfg)
    scope(cfg,a.account,a.protected_account,recovery.aws(region,"sts","get-caller-identity")["Account"])
    commit=checkout_identity(ROOT)
    if commit!=a.commit:
        raise ValueError("Commit mismatch")
    evidence=preflight(private_file(a.preflight),a.preflight_sha256,account,a.protected_account,commit,dt.datetime.now(dt.timezone.utc))
    budget=budget_check(recovery.aws(region,"budgets","describe-budget","--account-id",account,"--budget-name",a.budget_name)["Budget"],a.max_usd)
    raw=private_file(a.plan)
    # Regenerate plan JSON from the exact private binary copy. No init/apply.
    # Terraform show needs the installed provider schemas in the reviewed checkout.
    with tempfile.TemporaryDirectory(prefix="nova-rebuild-review-") as tmp:
        scratch=Path(tmp)
        states,manifest=recovery.snapshot(region,bucket,account,scratch)
        empty_states(states)
        plan_copy=scratch/"review.tfplan"
        plan_copy.write_bytes(raw)
        plan_copy.chmod(0o600)
        env={k:v for k,v in os.environ.items() if not k.startswith(("TF_CLI_ARGS","AWS_ENDPOINT_URL"))}
        result=subprocess.run(["terraform","show","-json",str(plan_copy)],cwd=ROOT,env=env,
                              check=True,capture_output=True,timeout=180)
        managed=create_plan(json.loads(result.stdout))
        recovery.verify_unchanged(region,bucket,account,manifest)
        if recovery.aws(region,"sts","get-caller-identity")["Account"]!=account or checkout_identity(ROOT)!=commit or private_file(a.plan)!=raw:
            raise ValueError("Review scope changed")
    return {"status":"FRESH_BASELINE_REVIEW_REQUIRED","account":account,"protected_account":a.protected_account,
            "region":region,"commit":commit,"budget":budget,**evidence,"plan_sha256":hashlib.sha256(raw).hexdigest(),
            "plan_json_sha256":hashlib.sha256(result.stdout).hexdigest(),"create_addresses":managed,
            "state_versions":[{"key":m["key"],"present":m["present"],"version":m.get("version")} for m in manifest],
            "plan_backend_provenance_verified":False,"apply_authorized":False,"remote_write":False,
            "destructive_rebuild_enabled":False}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("account","protected-account","commit","preflight-sha256","budget-name","max-usd"):
        p.add_argument("--"+k,required=True)
    p.add_argument("--preflight",type=Path,required=True)
    p.add_argument("--plan",type=Path,required=True)
    a=p.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(review(a),indent=2))
        return 2
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        print("Fresh rebuild review blocked: "+type(exc).__name__,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
