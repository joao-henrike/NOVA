#!/usr/bin/env python3
"""Read-only quiescence evidence, not a distributed lock or cutover approval."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from nova_config import load_config
from secret_rotation_review import aws

CLUSTER = "cloudstart-dev-cluster"
LEGACY = "cloudstart-dev-monitoring"
FAMILIES = frozenset([LEGACY] + [
    "cloudstart-dev-mon-split-" + name
    for name in ("grafana", "zabbix-web", "zabbix-server", "collector", "db-init")
])


def snapshot(account, region, call):
    cluster_arn = f"arn:aws:ecs:{region}:{account}:cluster/{CLUSTER}"
    task_prefix = f"arn:aws:ecs:{region}:{account}:task-definition/"
    task_arn_prefix = f"arn:aws:ecs:{region}:{account}:task/"
    result = call(region, "ecs", "describe-services", "--cluster", CLUSTER, "--services", LEGACY)
    if result.get("failures") or len(result["services"]) != 1:
        raise ValueError("Legacy service inventory incomplete")
    s = result["services"][0]
    if (s["clusterArn"] != cluster_arn or s["serviceName"] != LEGACY
            or s["status"] != "ACTIVE"
            or not re.fullmatch(re.escape(task_prefix + LEGACY + ":") + r"[1-9][0-9]*", s["taskDefinition"])):
        raise ValueError("Legacy service identity mismatch")
    counts = {k: s[k] for k in ("desiredCount", "runningCount", "pendingCount")}
    if any(type(n) is not int or n != 0 for n in counts.values()):
        raise ValueError("Legacy service is not quiescent")
    deployments = s["deployments"]
    if (len(deployments) != 1 or deployments[0].get("status") != "PRIMARY"
            or deployments[0].get("rolloutState") != "COMPLETED"
            or deployments[0].get("taskDefinition") != s["taskDefinition"]
            or any(deployments[0].get(k) != 0 for k in counts)):
        raise ValueError("Legacy deployment is not quiescent")
    # STOPPED desired status can include tasks that are still stopping.
    # Inspect both lists and require final STOPPED state for all scoped tasks.
    arns = set()
    for desired in ("RUNNING", "STOPPED"):
        rows = call(region, "ecs", "list-tasks", "--cluster", CLUSTER, "--desired-status", desired)
        if rows.get("nextToken") or not isinstance(rows["taskArns"], list):
            raise ValueError("Task inventory incomplete")
        for arn in rows["taskArns"]:
            if not isinstance(arn, str) or not arn.startswith(task_arn_prefix):
                raise ValueError("Task scope mismatch")
            arns.add(arn)
    tasks = []
    ordered = sorted(arns)
    for start in range(0, len(ordered), 100):
        batch = ordered[start:start + 100]
        rows = call(region, "ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", *batch)
        if rows.get("failures") or sorted(t["taskArn"] for t in rows["tasks"]) != batch:
            raise ValueError("Task description incomplete")
        for task in rows["tasks"]:
            definition = task["taskDefinitionArn"]
            if task["clusterArn"] != cluster_arn or not definition.startswith(task_prefix):
                raise ValueError("Task definition outside scope")
            family, sep, revision = definition[len(task_prefix):].partition(":")
            if not sep or not re.fullmatch(r"[1-9][0-9]*", revision):
                raise ValueError("Invalid task definition revision")
            if family not in FAMILIES:
                continue
            if task["lastStatus"] != "STOPPED" or task["desiredStatus"] != "STOPPED":
                raise ValueError("Monitoring task is running, pending or stopping")
            tasks.append(task["taskArn"])
    return {"legacy_definition": s["taskDefinition"], "deployment_id": deployments[0]["id"],
            "counts": counts, "stopped_scoped_tasks": sorted(tasks)}


def review(account, protected, region, call=aws):
    if (not all(re.fullmatch(r"[0-9]{12}", x) for x in (account, protected))
            or account == protected or region != "us-east-1"):
        raise ValueError("Distinct reviewed sandbox required")
    if call(region, "sts", "get-caller-identity")["Account"] != account:
        raise ValueError("AWS account mismatch")
    before = snapshot(account, region, call)
    after = snapshot(account, region, call)
    if before != after or call(region, "sts", "get-caller-identity")["Account"] != account:
        raise ValueError("Inventory changed during review")
    return {"status": "REVIEW_REQUIRED", "account": account, "region": region,
            "scope": sorted(FAMILIES), "evidence": after, "mutation_performed": False,
            "distributed_lock_held": False, "external_writers_verified": False,
            "cutover_authorized": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--account", required=True)
    p.add_argument("--protected-account", required=True)
    a = p.parse_args()
    try:
        if not os.environ.get("NOVA_CONFIG_ENV") or any(k.startswith("AWS_ENDPOINT_URL") for k in os.environ):
            raise ValueError("Explicit metadata and standard AWS endpoints required")
        cfg = load_config()
        if a.account != cfg["EXPECTED_AWS_ACCOUNT_ID"]:
            raise ValueError("Selected account mismatch")
        result = review(a.account, a.protected_account, cfg["AWS_REGION"])
        digest = hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        print(json.dumps({**result, "review_sha256": digest}, indent=2))
        return 2
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print("Monitoring cutover evidence blocked: " + type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
