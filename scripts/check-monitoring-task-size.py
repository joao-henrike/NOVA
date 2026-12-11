#!/usr/bin/env python3
"""Reject oversized monitoring task payloads before approval/apply; no secrets printed."""
import json
import sys

# Reserve 5,536 bytes for API envelope, volumes, tags, task settings and escaping.
CONTAINERS_LIMIT = 60_000
ADDRESS = "aws_ecs_task_definition.monitoring"


def check(plan):
    for entry in plan["resource_changes"]:
        if entry["address"] != ADDRESS:
            continue
        change = entry["change"]
        if "create" not in change["actions"] and "update" not in change["actions"]:
            continue
        raw = (change.get("after") or {}).get("container_definitions")
        if not isinstance(raw, str):
            raise ValueError("monitoring container definitions are unknown before apply")
        containers = json.loads(raw)
        if not isinstance(containers, list) or not containers:
            raise ValueError("invalid monitoring container definitions")
        # Count both Terraform's UTF-8 form and conservative ASCII JSON serialization.
        size = max(len(raw.encode("utf-8")), len(json.dumps(containers, ensure_ascii=True).encode("utf-8")))
        print(f"Monitoring container definitions: {size} bytes / {CONTAINERS_LIMIT} safety limit")
        if size > CONTAINERS_LIMIT:
            raise ValueError("monitoring task payload exceeds safe ECS limit")
    return True


if __name__ == "__main__":
    try:
        with open(sys.argv[1], encoding="utf-8") as f:
            check(json.load(f))
    except (ValueError, KeyError, IndexError, OSError, TypeError):
        print("BLOCKED: monitoring task size cannot be verified or exceeds safety limit", file=sys.stderr)
        sys.exit(1)
