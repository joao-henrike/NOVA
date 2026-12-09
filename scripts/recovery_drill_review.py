#!/usr/bin/env python3
"""Offline recovery drill evidence contract; self-reported, not attestation."""
import argparse
import datetime as dt
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from disaster_recovery_review import stamp


def validate(m):
    required={"commit","protected_account","sandbox_account","source_snapshot_sha256","restore_evidence_sha256",
              "failure_utc","restore_started_utc","service_verified_utc","recovered_data_utc",
              "rto_minutes","rpo_minutes","invariants"}
    if set(m)!=required:
        raise ValueError("Incomplete or unexpected drill evidence")
    if not all(re.fullmatch(r"[0-9]{12}",m[k]) for k in ("protected_account","sandbox_account")) or m["protected_account"]==m["sandbox_account"]:
        raise ValueError("Isolated sandbox required")
    if not re.fullmatch(r"[0-9a-f]{40}",m["commit"]) or not all(re.fullmatch(r"[0-9a-f]{64}",m[k]) for k in ("source_snapshot_sha256","restore_evidence_sha256")):
        raise ValueError("Commit and evidence hashes required")
    for k in ("rto_minutes","rpo_minutes"):
        if type(m[k]) not in (int,float) or not math.isfinite(m[k]) or m[k]<=0:
            raise ValueError("Invalid objective")
    failed,started,verified,recovered=(stamp(m[k]) for k in ("failure_utc","restore_started_utc","service_verified_utc","recovered_data_utc"))
    if not recovered<=failed<=started<=verified<=dt.datetime.now(dt.timezone.utc):
        raise ValueError("Invalid drill chronology")
    keys={"schema","synthetic_data","application_health","grafana_history","source_unchanged"}
    if set(m["invariants"])!=keys or any(type(v) is not bool for v in m["invariants"].values()):
        raise ValueError("Exact boolean invariant evidence required")
    rto=(verified-failed).total_seconds()/60
    rpo=(failed-recovered).total_seconds()/60
    checks={"rto_within_objective":rto<=m["rto_minutes"],"rpo_within_objective":rpo<=m["rpo_minutes"],
            "all_reported_invariants":all(m["invariants"].values())}
    return {"status":"REVIEW_REQUIRED" if all(checks.values()) else "FAILED_OBJECTIVES",
            "reported_rto_minutes":rto,"reported_rpo_minutes":rpo,"checks":checks,
            "manifest_sha256":hashlib.sha256(json.dumps(m,sort_keys=True,separators=(",",":")).encode()).hexdigest(),
            "provenance_verified":False,"production_approved":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest",type=Path)
    a=p.parse_args()
    try:
        result=validate(json.loads(a.manifest.read_text()))
        print(json.dumps(result,indent=2))
        return 2 if result["status"]=="REVIEW_REQUIRED" else 1
    except (ValueError,TypeError,KeyError,OSError) as exc:
        print("Drill evidence rejected: "+type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
