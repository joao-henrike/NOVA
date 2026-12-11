#!/usr/bin/env python3
"""Bounded, read-only ECS rollout gate. Never starts, stops or updates tasks."""
import json
import subprocess
import sys
import time


def evaluate(payload, expected):
    services = payload.get("services", [])
    if payload.get("failures") or sorted(s.get("serviceName") for s in services) != sorted(expected):
        raise RuntimeError("ECS service inventory incomplete")
    stable = True
    for service in services:
        name = service["serviceName"]
        deployments = service.get("deployments", [])
        primary = [d for d in deployments if d.get("status") == "PRIMARY"]
        if service.get("status") != "ACTIVE" or len(primary) != 1:
            raise RuntimeError(f"{name}: service is not ACTIVE or PRIMARY deployment missing")
        if primary[0].get("rolloutState") == "FAILED":
            raise RuntimeError(f"{name}: PRIMARY rollout FAILED")
        complete = (
            len(deployments) == 1
            and primary[0].get("rolloutState") == "COMPLETED"
            and service["runningCount"] == service["desiredCount"]
            and service["pendingCount"] == 0
        )
        stable = stable and complete
        print(f"{name}: {service['runningCount']}/{service['desiredCount']} "
              f"pending={service['pendingCount']} rollout={primary[0].get('rolloutState')}", flush=True)
    return stable


def main(region, cluster, services):
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        result = subprocess.run(
            ["aws", "ecs", "describe-services", "--region", region, "--cluster", cluster,
             "--services", *services, "--output", "json", "--no-cli-pager",
             "--cli-connect-timeout", "10", "--cli-read-timeout", "30"],
            check=True, capture_output=True, text=True, timeout=min(60, remaining),
        )
        if evaluate(json.loads(result.stdout), services):
            return 0
        time.sleep(min(15, max(0, deadline - time.monotonic())))
    raise RuntimeError("ECS services did not stabilize within 30 minutes")


if __name__ == "__main__":
    try:
        if len(sys.argv) < 4:
            raise ValueError("usage: wait-ecs-stable.py REGION CLUSTER SERVICE...")
        sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
    except Exception as exc:
        print(f"ECS stability gate failed: {exc}", file=sys.stderr)
        sys.exit(1)
