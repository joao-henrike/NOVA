#!/usr/bin/env python3
"""Terraform-native duplicate-state rehearsal on private local copies only."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import state_recovery_local as local


def normalized(state):
    # Terraform may rewrite serialization order and record its own version/serial.
    # Everything else, including lineage, outputs and instance payloads, must match.
    result=json.loads(json.dumps(state))
    for key in ("serial","terraform_version"):
        result.pop(key,None)
    # Terraform state v4 can represent absent check results as null.
    if result.get("check_results") is None:
        result.pop("check_results",None)
    for resource in result["resources"]:
        resource["instances"].sort(key=lambda x:json.dumps(x,sort_keys=True))
    result["resources"].sort(key=lambda x:json.dumps(x,sort_keys=True))
    return result


def selected_addresses(original,candidate):
    a,b=local.instances(original),local.instances(candidate)
    if not b.keys()<=a.keys():
        raise ValueError("Candidate adds instances")
    removed=sorted(a.keys()-b.keys())
    if any(a[k][1]["type"] not in local.SUPPORTED for k in removed):
        raise ValueError("Unsupported deletion")
    # Validate exact remaining managed payload before asking Terraform to act.
    if any(a[k][2]!=b[k][2] or a[k][1].get("provider")!=b[k][1].get("provider") for k in b):
        raise ValueError("Retained instance changed")
    return removed


def terraform(binary,root,*args):
    # Empty local configuration, no AWS credentials, no inherited TF_CLI_ARGS,
    # no plugin cache, no remote backend or provider initialization.
    env={"PATH":os.defpath,"HOME":str(root),"TF_DATA_DIR":str(root/"tf-data"),
         "TF_CLI_CONFIG_FILE":str(root/"terraform.rc"),"TF_IN_AUTOMATION":"1",
         "TF_INPUT":"0","CHECKPOINT_DISABLE":"1","LANG":"C"}
    p=subprocess.run([binary,*args],cwd=root,env=env,capture_output=True,timeout=90)
    if p.returncode:
        raise RuntimeError("Terraform local command failed")
    return p.stdout


def native_check(binary,root,original_raw,candidate_raw):
    original,candidate=json.loads(original_raw),json.loads(candidate_raw)
    removed=selected_addresses(original,candidate)
    (root/"terraform.rc").write_text("")
    (root/"original.tfstate").write_bytes(original_raw)
    (root/"candidate.tfstate").write_bytes(candidate_raw)
    (root/"working.tfstate").write_bytes(original_raw)
    version=json.loads(terraform(binary,root,"version","-json"))["terraform_version"]
    if not re.fullmatch(r"1\.16\.(?:[4-9]|[1-9][0-9]+)",version):
        raise ValueError("Repository Terraform version required")
    def addresses(name):
        return set(terraform(binary,root,"state","list","-state="+name).decode().splitlines())
    original_addresses=addresses("original.tfstate")
    expected_addresses=addresses("candidate.tfstate")
    if original_addresses-expected_addresses!=set(removed) or expected_addresses-original_addresses:
        raise ValueError("Native address inventory differs from reviewed candidate")
    if removed:
        if len(removed)>100:
            raise ValueError("Review at most 100 exact instances per state")
        terraform(binary,root,"state","rm","-dry-run","-state=working.tfstate",*removed)
        terraform(binary,root,"state","rm","-state=working.tfstate","-backup=working-backup.tfstate",*removed)
    result=json.loads((root/"working.tfstate").read_bytes())
    if normalized(result)!=normalized(candidate) or addresses("working.tfstate")!=expected_addresses:
        actual, expected=normalized(result),normalized(candidate)
        fields=sorted(k for k in actual.keys()|expected.keys() if actual.get(k)!=expected.get(k))
        raise ValueError("Native state differs from candidate in fields: "+",".join(fields))
    if result["serial"] < original["serial"] or (removed and result["serial"]<=original["serial"]):
        raise ValueError("Unexpected native serial")
    if (root/"original.tfstate").read_bytes()!=original_raw or (root/"candidate.tfstate").read_bytes()!=candidate_raw:
        raise ValueError("Source evidence changed")
    return {"removed_count":len(removed),"terraform_version":version,
            "native_serial":result["serial"],"candidate_serial":candidate["serial"],
            "semantic_match":True}


def rehearse(transaction,expected,account,output):
    tx=local.verify(transaction,expected,account)
    binary=shutil.which("terraform")
    if not binary:
        raise ValueError("Terraform executable required")
    binary=str(Path(binary).resolve())
    results=[]
    for record in tx["records"]:
        index=record["index"]
        original=local.read_private(Path(transaction),f"original-{index}.json")
        candidate=local.read_private(Path(transaction),f"candidate-{index}.json")
        if local.digest(original)!=record["original_sha256"] or local.digest(candidate)!=record["candidate_sha256"]:
            raise ValueError("Transaction changed during rehearsal")
        if index==0 and original!=candidate:
            raise ValueError("Canonical state must stay byte-identical")
        with tempfile.TemporaryDirectory(prefix="nova-native-state-") as tmp:
            result=native_check(binary,Path(tmp),original,candidate)
        results.append({"key":record["key"],**result})
    if local.verify(transaction,expected,account)!=tx:
        raise ValueError("Transaction changed")
    dest=local.new_dir(output)
    report={"status":"LOCAL_NATIVE_REHEARSAL_PASSED","account":account,
            "source_transaction_sha256":expected,"records":results,
            "remote_write":False,"provider_schema_verified":False,"live_plan_verified":False}
    raw=local.encode(report)
    local.write_private(dest,"native-review.json",raw)
    local.write_private(dest,"COMPLETE",(local.digest(raw)+"\n").encode())
    return {"status":report["status"],"report_sha256":local.digest(raw),"states":len(results),
            "remote_write":False,"provider_schema_verified":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account",required=True)
    p.add_argument("--transaction",type=Path,required=True)
    p.add_argument("--transaction-sha256",required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    os.umask(0o077)
    try:
        if not re.fullmatch(r"[0-9]{12}",a.account):
            raise ValueError("Invalid account")
        print(json.dumps(rehearse(a.transaction,a.transaction_sha256,a.account,a.output),indent=2))
        return 0
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as exc:
        print("Native state rehearsal blocked: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
