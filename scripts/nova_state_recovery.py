#!/usr/bin/env python3
"""INF-26: version-pinned, read-only recovery inventory and private local backup."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path
from datetime import datetime, timezone
from nova_config import load_config

LEGACY = (
    "cloudstart/redeploy-2026-10-08/terraform.tfstate",
    "cloudstart/terraform.tfstate",
)
CANONICAL = "cloudstart/dev/terraform.tfstate"
HELPERS = runpy.run_path(str(Path(__file__).with_name("check-cloud-state-ownership.py")))
NAMED = HELPERS["RESOURCE_TYPES"]
GLOBAL = {"aws_iam_role", "aws_iam_role_policy", "aws_iam_policy", "aws_iam_openid_connect_provider", "aws_s3_bucket", "aws_ecr_repository", "aws_secretsmanager_secret", "aws_kms_key"}


class Blocked(RuntimeError):
    pass


def aws(region, *args, missing=False):
    p = subprocess.run(["aws", *args, "--region", region, "--output", "json", "--no-cli-pager"],
                       capture_output=True, text=True, check=False)
    if p.returncode:
        if missing and re.search(r"\((?:404|NoSuchKey|NotFound)\)", p.stderr):
            return None
        raise Blocked(f"AWS read failed: {args[0]} {args[1]} (exit {p.returncode})")
    return json.loads(p.stdout) if p.stdout.strip() else {}


def config_scope(config):
    account = config["EXPECTED_AWS_ACCOUNT_ID"]
    region = config["AWS_REGION"]
    bucket = config.get("TF_STATE_BUCKET")
    key = config.get("TF_STATE_KEY")
    legacy = set(config.get("LEGACY_TF_STATE_KEYS", "").split(","))
    if not re.fullmatch(r"[0-9]{12}", account) or region != "us-east-1":
        raise Blocked("Invalid account or region")
    if bucket != f"cloudstart-nova-terraform-state-{account}" or key != CANONICAL or legacy != set(LEGACY):
        raise Blocked("State scope differs from the reviewed NOVA contract")
    return account, region, bucket


def managed(state):
    if state.get("version") != 4 or not isinstance(state.get("resources"), list):
        raise Blocked("Unsupported Terraform state format")
    for r in state["resources"]:
        if r.get("mode") != "managed":
            continue
        for i in r.get("instances", []):
            attrs = i.get("attributes")
            if not isinstance(attrs, dict) or i.get("deposed") or i.get("status") == "tainted":
                raise Blocked("Unsupported, deposed or tainted state instance; manual review required")
            address = ".".join(filter(None, (r.get("module"), r["type"], r["name"])))
            if "index_key" in i:
                address += "[" + json.dumps(i["index_key"], ensure_ascii=True) + "]"
            yield address, r["type"], attrs


def identity(kind, attrs):
    # IDs scoped by provider type; never equate a recreated named object solely by name.
    if kind == "aws_iam_role":
        return str(attrs.get("unique_id") or "")
    if kind == "aws_db_instance":
        return str(attrs.get("resource_id") or attrs.get("id") or "")
    return str(attrs.get("id") or attrs.get("arn") or "")


def plan(states, lookup):
    canonical = states.get(CANONICAL)
    current = list(managed(canonical)) if canonical else []
    index = {}
    for address, kind, attrs in current:
        ident = identity(kind, attrs)
        if ident:
            index.setdefault((kind, ident), []).append(address)
    vpc = HELPERS["canonical_vpc"](canonical or {})
    rows = []
    for key in LEGACY:
        if key not in states:
            continue
        for address, kind, attrs in managed(states[key]):
            ident = identity(kind, attrs)
            owners = index.get((kind, ident), []) if ident else []
            # No action is executable. Unsupported types and uncertain name matches are blockers.
            name = HELPERS["display_name"](kind, attrs)
            if kind in {"aws_ecr_repository", "aws_iam_role", "aws_secretsmanager_secret", "aws_db_subnet_group"} and not name:
                name = str(attrs.get("name") or attrs.get("id") or "")
            scope = "global-or-regional-shared" if kind in GLOBAL else "vpc-or-dependent"
            if kind not in NAMED or not name:
                status = "UNVERIFIED_TYPE_OR_NAME"
            else:
                live = lookup(kind, name)
                if live is None:
                    status = "NAME_NOT_FOUND_REVIEW"
                elif vpc and live.get("vpc") and live["vpc"] != vpc:
                    status = "FOREIGN_VPC"
                elif kind == "aws_iam_role":
                    status = "NAMED_ROLE_REVIEW"
                elif not ident or str(live.get("id")) != ident:
                    status = "IDENTITY_MISMATCH"
                elif owners:
                    status = "DUPLICATE_CANONICAL_REFERENCE"
                elif not vpc:
                    status = "CANONICAL_VPC_UNVERIFIED"
                else:
                    status = "LIVE_LEGACY_ONLY"
            rows.append({"state": key, "address": address, "type": kind, "scope": scope,
                         "status": status, "canonical_references": sorted(owners)})
    # Detect duplicated references across all legacy states, including unsupported types.
    duplicates = {}
    for key, state in states.items():
        for address, kind, attrs in managed(state):
            ident = identity(kind, attrs)
            if ident:
                duplicates.setdefault((kind, ident), []).append((key, address))
    cross = [sorted([{"state": key, "address": addr} for key, addr in refs],
                    key=lambda x: (x["state"], x["address"]))
             for refs in duplicates.values() if len({k for k, _ in refs}) > 1]
    return {"canonical_present": canonical is not None, "canonical_vpc_present": bool(vpc),
            "legacy_instances": sorted(rows, key=lambda r: (r["state"], r["address"])),
            "cross_state_references": sorted(cross, key=lambda r: (r[0]["state"], r[0]["address"])),
            "status": "REVIEW_REQUIRED" if rows or cross else "NO_LEGACY_INSTANCES",
            "execution": "DISABLED"}


def snapshot(region, bucket, account, directory, call=aws):
    common = ("--bucket", bucket, "--expected-bucket-owner", account)
    if call(region, "s3api", "get-bucket-versioning", *common).get("Status") != "Enabled":
        raise Blocked("S3 versioning is not enabled")
    states, manifest = {}, []
    keys = (CANONICAL, *LEGACY)
    def check_lock(key):
        if call(region, "s3api", "head-object", *common, "--key", key + ".tflock", missing=True) is not None:
            raise Blocked("Terraform state lock exists; do not remove it")
    for key in keys:
        check_lock(key)
    for i, key in enumerate(keys):
        head = call(region, "s3api", "head-object", *common, "--key", key, missing=True)
        if head is None:
            manifest.append({"key": key, "present": False})
            continue
        version = head.get("VersionId")
        if not version or version == "null":
            raise Blocked("State has no immutable S3 version")
        dest = directory / f"state-{i}.json"
        # Directory is newly created and private; state contents must not be printed.
        result = call(region, "s3api", "get-object", *common, "--key", key, "--version-id", version, str(dest))
        if result.get("VersionId") != version:
            raise Blocked("Downloaded S3 version does not match")
        raw = dest.read_bytes()
        if len(raw) != head.get("ContentLength"):
            raise Blocked("State backup length mismatch")
        os.chmod(dest, 0o600)
        state = json.loads(raw)
        list(managed(state))
        if not isinstance(state.get("lineage"), str) or not isinstance(state.get("serial"), int):
            raise Blocked("Invalid state lineage or serial")
        states[key] = state
        manifest.append({"key": key, "present": True, "version": version, "etag": head.get("ETag"),
                         "sha256": hashlib.sha256(raw).hexdigest(), "file": dest.name,
                         "lineage": state["lineage"], "serial": state["serial"]})
    verify_unchanged(region, bucket, account, manifest, call)
    return states, manifest


def verify_unchanged(region, bucket, account, manifest, call=aws):
    common = ("--bucket", bucket, "--expected-bucket-owner", account)
    for entry in manifest:
        key = entry["key"]
        head = call(region, "s3api", "head-object", *common, "--key", key, missing=True)
        if entry["present"]:
            if not head or head.get("VersionId") != entry["version"] or head.get("ETag") != entry["etag"]:
                raise Blocked("State changed during inventory")
        elif head is not None:
            raise Blocked("Previously absent state appeared during inventory")
        if call(region, "s3api", "head-object", *common, "--key", key + ".tflock", missing=True) is not None:
            raise Blocked("Terraform lock appeared during inventory")


def write_json(path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account", required=True)
    p.add_argument("--backup-dir", required=True, type=Path, help="New private directory, outside tracked files")
    a = p.parse_args()
    os.umask(0o077)
    try:
        account, region, bucket = config_scope(load_config())
        if a.account != account or aws(region, "sts", "get-caller-identity")["Account"] != account:
            raise Blocked("Account confirmation or STS mismatch")
        root = a.backup_dir.resolve()
        repo = Path(__file__).resolve().parents[1]
        if root.is_relative_to(repo) and not root.is_relative_to(repo / ".deploy"):
            raise Blocked("Use an external private directory or ignored .deploy directory")
        root.mkdir(mode=0o700, parents=False, exist_ok=False)
        states, manifest = snapshot(region, bucket, account, root)
        result = plan(states, HELPERS["live_lookup"](region))
        verify_unchanged(region, bucket, account, manifest)
        write_json(root / "manifest.json", {"account": account, "region": region, "bucket": bucket,
                   "timestamp": datetime.now(timezone.utc).isoformat(), "states": manifest})
        write_json(root / "review.json", result)
        print(f"{result['status']}: {len(result['legacy_instances'])} legacy instances; execution disabled")
        print(f"Private recovery evidence: {root}")
        return 2 if result["status"] == "REVIEW_REQUIRED" else 0
    except (Blocked, OSError, ValueError, KeyError, RuntimeError) as exc:
        # Do not print raw state, AWS response bodies or credentials.
        print(f"Recovery inventory blocked: {type(exc).__name__}. Check scope, permissions, locks and backup directory.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
