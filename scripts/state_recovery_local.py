#!/usr/bin/env python3
"""Offline duplicate-state recovery rehearsal. Never calls AWS or Terraform."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import nova_state_recovery as inventory

# Names alone are not stable identities. Require the proven ID for these types.
SUPPORTED = {"aws_lb", "aws_lb_target_group", "aws_db_instance",
             "aws_secretsmanager_secret", "aws_ecs_cluster"}
KEYS = (inventory.CANONICAL, *inventory.LEGACY)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def private_dir(path):
    path = Path(path)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Require a private owned directory (0700)")
    return path


def read_private(root, name):
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("Invalid evidence filename")
    with os.fdopen(os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Require a private owned regular file")
        return f.read()


def write_private(root, name, raw):
    with (root / name).open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def new_dir(path):
    path = Path(path)
    repo = Path(__file__).resolve().parents[1]
    resolved = path.resolve()
    if resolved.is_relative_to(repo) and not resolved.is_relative_to(repo / ".deploy"):
        raise ValueError("Use a private external path or ignored .deploy directory")
    path.mkdir(mode=0o700, exist_ok=False)
    return private_dir(path)


def load_backup(root, account, manifest_hash, review_hash):
    root = private_dir(root)
    manifest_raw = read_private(root, "manifest.json")
    review_raw = read_private(root, "review.json")
    if digest(manifest_raw) != manifest_hash or digest(review_raw) != review_hash:
        raise ValueError("Evidence hash mismatch")
    manifest, review = json.loads(manifest_raw), json.loads(review_raw)
    if (manifest["account"] != account or manifest["region"] != "us-east-1"
            or manifest["bucket"] != "cloudstart-nova-terraform-state-" + account):
        raise ValueError("Evidence scope mismatch")
    entries = manifest["states"]
    if len(entries) != len(KEYS) or {e["key"] for e in entries} != set(KEYS):
        raise ValueError("Incomplete state inventory")
    originals = {}
    for entry in entries:
        key = entry["key"]
        if entry["present"] is False:
            continue
        if entry["present"] is not True or not entry["version"] or entry["version"] == "null":
            raise ValueError("Missing pinned version")
        name = "state-" + str(KEYS.index(key)) + ".json"
        if entry["file"] != name:
            raise ValueError("Unexpected backup file")
        raw = read_private(root, name)
        state = json.loads(raw)
        if (digest(raw) != entry["sha256"] or state["serial"] != entry["serial"]
                or state["lineage"] != entry["lineage"]):
            raise ValueError("Backup integrity mismatch")
        list(inventory.managed(state))
        originals[key] = raw
    if inventory.CANONICAL not in originals or not review.get("canonical_vpc_present"):
        raise ValueError("Canonical state and VPC evidence required")
    return originals, review


def instances(state):
    result = {}
    for resource in state["resources"]:
        if resource.get("mode") != "managed":
            continue
        base = ".".join(filter(None, (resource.get("module"), resource["type"], resource["name"])))
        for instance in resource.get("instances", []):
            address = base
            if "index_key" in instance:
                address += "[" + json.dumps(instance["index_key"], ensure_ascii=True) + "]"
            if address in result:
                raise ValueError("Ambiguous instance address")
            result[address] = (base, resource, instance)
    return result


def stable_id(kind, attrs):
    if kind == "aws_db_instance":
        value = attrs.get("resource_id") or attrs.get("id", "")
        if not isinstance(value, str) or not value.startswith("db-"):
            raise ValueError("RDS immutable resource ID required")
        return value
    value = attrs.get("arn") or attrs.get("id", "")
    if not isinstance(value, str) or not value.startswith("arn:"):
        raise ValueError("Stable resource ARN required")
    return value


def candidate_states(originals, review, operations):
    states = {key: json.loads(raw) for key, raw in originals.items()}
    canonical = instances(states[inventory.CANONICAL])
    rows = {}
    for row in review["legacy_instances"]:
        k = (row["state"], row["address"])
        if k in rows:
            raise ValueError("Ambiguous review evidence")
        rows[k] = row
    if not isinstance(operations, list) or not operations:
        raise ValueError("Specify an explicit nonempty operation list")
    selected = set()
    removed = {}
    for op in operations:
        if set(op) != {"state", "address", "canonical_address"}:
            raise ValueError("Unknown operation fields")
        key, address, target = op["state"], op["address"], op["canonical_address"]
        if key not in inventory.LEGACY or key not in states or (key, address) in selected:
            raise ValueError("Invalid or repeated source")
        row = rows[(key, address)]
        if row["status"] != "DUPLICATE_CANONICAL_REFERENCE" or row["canonical_references"] != [target]:
            raise ValueError("Only unambiguous reviewed duplicate references are supported")
        base, source, src = instances(states[key])[address]
        _, dest, dst = canonical[target]
        kind = source["type"]
        if kind not in SUPPORTED or kind != dest["type"]:
            raise ValueError("Resource type requires manual recovery")
        if (row["type"] != kind or source.get("provider") != dest.get("provider")
                or not source.get("provider") or src.get("schema_version") != dst.get("schema_version")
                or stable_id(kind, src["attributes"]) != stable_id(kind, dst["attributes"])
                or src != dst):
            raise ValueError("Identity, schema, provider or exact instance payload mismatch")
        selected.add((key, address))
        removed.setdefault(key, []).append((base, source, src))
    # Refuse to break references from retained instances, including data resources.
    for key, entries in removed.items():
        bases = {base for base, _, _ in entries}
        deleted = {id(src) for _, _, src in entries}
        for resource in states[key]["resources"]:
            for instance in resource.get("instances", []):
                if id(instance) not in deleted and any(
                    dep in bases or any(dep.startswith(base + "[") for base in bases)
                    for dep in instance.get("dependencies", [])
                ):
                    raise ValueError("Retained resource depends on a selected source")
        # Root outputs are opaque; require separate reviewed migration if present.
        if states[key].get("outputs"):
            raise ValueError("Legacy outputs require manual review")
        touched = {id(resource) for _, resource, _ in entries}
        for _, resource, instance in entries:
            resource["instances"].remove(instance)
        states[key]["resources"] = [r for r in states[key]["resources"]
                                    if id(r) not in touched or r.get("instances")]
        states[key]["serial"] += 1
        list(inventory.managed(states[key]))
    return {key: encode(states[key]) if key in removed else raw for key, raw in originals.items()}


def prepare(backup, output, account, manifest_hash, review_hash, operations):
    originals, review = load_backup(backup, account, manifest_hash, review_hash)
    candidates = candidate_states(originals, review, operations)
    root = new_dir(output)
    records = []
    for key in KEYS:
        if key not in originals:
            continue
        index = KEYS.index(key)
        original, candidate = originals[key], candidates[key]
        write_private(root, f"original-{index}.json", original)
        write_private(root, f"candidate-{index}.json", candidate)
        records.append({"key": key, "index": index, "original_sha256": digest(original),
                        "candidate_sha256": digest(candidate), "changed": original != candidate})
    result = {"account": account, "source_manifest_sha256": manifest_hash,
              "source_review_sha256": review_hash, "operation_count": len(operations),
              "records": records, "execution": "LOCAL_ONLY", "remote_write": False}
    raw = encode(result)
    write_private(root, "transaction.json", raw)
    # Completion marker is written last. Interrupted bundles are never accepted.
    write_private(root, "COMPLETE", (digest(raw) + "\n").encode())
    return {"status": "LOCAL_CANDIDATE_READY", "operations": len(operations),
            "transaction_sha256": digest(raw), "remote_write": False}


def verify(root, expected, account):
    root = private_dir(root)
    raw = read_private(root, "transaction.json")
    if digest(raw) != expected or read_private(root, "COMPLETE").decode().strip() != expected:
        raise ValueError("Incomplete or altered transaction")
    tx = json.loads(raw)
    if tx["account"] != account or tx["execution"] != "LOCAL_ONLY" or tx["remote_write"] is not False:
        raise ValueError("Transaction scope mismatch")
    seen = set()
    for record in tx["records"]:
        index = record["index"]
        if index not in range(len(KEYS)) or record["key"] != KEYS[index] or index in seen:
            raise ValueError("Invalid transaction record")
        seen.add(index)
        for prefix in ("original", "candidate"):
            raw = read_private(root, f"{prefix}-{index}.json")
            if digest(raw) != record[prefix + "_sha256"]:
                raise ValueError("Transaction file hash mismatch")
    if 0 not in seen:
        raise ValueError("Canonical record missing")
    return tx


def rollback(root, output, expected, account):
    tx = verify(root, expected, account)
    target = new_dir(output)
    for r in tx["records"]:
        index = r["index"]
        raw = read_private(Path(root), f"original-{index}.json")
        if digest(raw) != r["original_sha256"]:
            raise ValueError("Original changed")
        write_private(target, f"state-{index}.json", raw)
    result = {"status": "LOCAL_ORIGINALS_RESTORED", "source_transaction_sha256": expected,
              "records": tx["records"], "remote_write": False}
    raw = encode(result)
    write_private(target, "rollback.json", raw)
    write_private(target, "COMPLETE", (digest(raw) + "\n").encode())
    return {"status": result["status"], "state_count": len(tx["records"]), "remote_write": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--backup", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--manifest-sha256", required=True)
    p.add_argument("--review-sha256", required=True)
    p.add_argument("--operations", type=Path, required=True)
    for action in ("verify", "rollback"):
        q = sub.add_parser(action)
        q.add_argument("--transaction", type=Path, required=True)
        q.add_argument("--transaction-sha256", required=True)
        if action == "rollback":
            q.add_argument("--output", type=Path, required=True)
    a = parser.parse_args()
    os.umask(0o077)
    try:
        if len(a.account) != 12 or not a.account.isascii() or not a.account.isdigit():
            raise ValueError("Invalid account")
        if a.action == "prepare":
            operations = json.loads(read_private(private_dir(a.operations.parent), a.operations.name))
            result = prepare(a.backup, a.output, a.account, a.manifest_sha256, a.review_sha256, operations)
        elif a.action == "verify":
            verify(a.transaction, a.transaction_sha256, a.account)
            result = {"status": "LOCAL_TRANSACTION_VERIFIED", "remote_write": False}
        else:
            result = rollback(a.transaction, a.output, a.transaction_sha256, a.account)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f"Local recovery blocked: {type(exc).__name__}. No remote changes.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
