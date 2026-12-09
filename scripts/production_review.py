#!/usr/bin/env python3
"""Offline production release review. No AWS calls, credentials or deploy."""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path


def validate(m):
    required = {"commit", "development_account", "production_account", "region",
                "state_bucket", "state_key", "frontend_digest", "backend_digest",
                "approved_monthly_usd", "rto_minutes", "rpo_minutes"}
    if set(m) != required:
        raise ValueError("Missing or unexpected release metadata")
    if not re.fullmatch(r"[0-9a-f]{40}", m["commit"]):
        raise ValueError("Expected immutable commit SHA")
    dev, prod = m["development_account"], m["production_account"]
    if not all(re.fullmatch(r"[0-9]{12}", x) for x in (dev, prod)) or dev == prod:
        raise ValueError("Production account must be distinct from development")
    if m["region"] != "us-east-1" or m["state_bucket"] != f"cloudstart-nova-terraform-state-{prod}" or m["state_key"] != "cloudstart/prod/terraform.tfstate":
        raise ValueError("Production state scope mismatch")
    for k in ("frontend_digest", "backend_digest"):
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", m[k]):
            raise ValueError("Image digest required")
    for k in ("approved_monthly_usd", "rto_minutes", "rpo_minutes"):
        if isinstance(m[k], bool) or not isinstance(m[k], (int, float)) or not math.isfinite(m[k]) or m[k] <= 0:
            raise ValueError("Positive finite budget and recovery objectives required")
    return {"status": "REVIEW_REQUIRED", "execution": "DISABLED",
            "manifest_sha256": hashlib.sha256(json.dumps({k:m[k] for k in sorted(required)},sort_keys=True,separators=(",",":")).encode()).hexdigest(),
            "checks": {"metadata_contract": "PASS", "independent_backend": "SKIP",
                       "image_provenance": "SKIP", "production_oidc": "SKIP",
                       "approved_plan": "SKIP", "restore_drill": "SKIP",
                       "budget_and_alert_delivery": "SKIP", "data_invariants": "SKIP",
                       "rollback_rehearsal": "SKIP", "production_root": "SKIP"}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    a = p.parse_args()
    try:
        print(json.dumps(validate(json.loads(a.manifest.read_text())), indent=2))
        return 2
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Release review rejected: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
